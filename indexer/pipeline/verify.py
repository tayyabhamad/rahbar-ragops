"""The verification stage (A1): runs after extraction and before chunking.

Every document gets a pass or a fail, with a reason, for four checks (RAGOps 4.2.1-4.2.4):

| Check        | Fails when                                                              |
| ------------ | ----------------------------------------------------------------------- |
| quality      | extraction raised; under MIN_CHARS of text (empty); garbled text        |
| completeness | source, title, version-or-date or page count missing; declared page     |
|              | count differs from the extracted one; a PDF without %%EOF; Markdown or  |
|              | text that ends mid-sentence                                             |
| recency      | a newer version of the same doc_id is already current (stale arrival),  |
|              | or the same doc_id@version arrived twice in this batch                  |
| uniqueness   | the same bytes or the same normalised text as another doc_id (exact),   |
|              | or a document vector within NEAR_DUP_THRESHOLD of another lineage (near)|

All four always run, so the report shows every problem a document has, not only the
first. Any fail sends the document to quarantine; it is not indexed. A newer version
passes recency and is marked to supersede the current one (the old version is archived
by ingest.py, never deleted).

The checks deliberately do not look for prompt injection: a document with an injected
instruction is well-formed, complete, current and unique. It is caught at query time by
the retrieval rail in the api (api/app/services/rails.py) and logged in the trace.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .lake import Registry
from .meta import DocMeta, version_key
from .models import Document

MIN_CHARS = int(os.environ.get("MIN_CHARS", 200))
MIN_LETTER_SHARE = float(os.environ.get("MIN_LETTER_SHARE", 0.6))
MAX_REPLACEMENT_SHARE = float(os.environ.get("MAX_REPLACEMENT_SHARE", 0.01))
MIN_WORDLIKE_SHARE = float(os.environ.get("MIN_WORDLIKE_SHARE", 0.5))
NEAR_DUP_THRESHOLD = float(os.environ.get("NEAR_DUP_THRESHOLD", 0.95))

WINDOW_CHARS = 1200
MAX_WINDOWS = 8
CHECKS = ("quality", "completeness", "recency", "uniqueness")

_WORDLIKE = re.compile(r"^[A-Za-z][A-Za-z'’\-]*$")
_VOWEL = re.compile(r"[aeiouyAEIOUY]")
_SENTENCE_END = re.compile(r"[.!?:;)\]\"'”’*|]$")
_STRUCTURAL = re.compile(r"^(#{1,6}\s|[-*•]\s|\d+[.)]\s|\|)")


@dataclass
class CheckResult:
    check: str
    passed: bool
    reason: str


@dataclass
class Verdict:
    file: str
    doc_id: str
    version: str | None
    checks: list[CheckResult]
    action: str               # index | supersede:<old_version> | quarantine | unchanged
    inferred: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)


@dataclass
class SeenDoc:
    """A document already accepted earlier in the same run."""

    doc_id: str
    sha256: str
    text_sha256: str
    vector: list[float] | None


def sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _text(doc: Document) -> str:
    return "\n".join(p.text for p in doc.pages)


def normalised_text_sha256(doc: Document) -> str:
    """Lower-cased, whitespace-collapsed text: the same document saved twice (or with its
    front matter changed) hashes the same."""
    return hashlib.sha256(" ".join(_text(doc).lower().split()).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------- quality

def check_quality(doc: Document | None, error: str | None) -> CheckResult:
    if error or doc is None:
        return CheckResult("quality", False, f"extraction failed: {error or 'no document'}")
    text = _text(doc)
    chars = [c for c in text if not c.isspace()]
    if len(chars) < MIN_CHARS:
        return CheckResult("quality", False,
                           f"empty: {len(chars)} characters of text (minimum {MIN_CHARS})")
    letters = sum(1 for c in chars if c.isalpha()) / len(chars)
    replacement = text.count("�") / len(chars)
    tokens = [t.strip(".,;:()[]\"'“”!?") for t in text.split()]
    tokens = [t for t in tokens if t]
    wordlike = sum(1 for t in tokens if _WORDLIKE.match(t) and _VOWEL.search(t)) / len(tokens)
    if letters < MIN_LETTER_SHARE or replacement > MAX_REPLACEMENT_SHARE \
            or wordlike < MIN_WORDLIKE_SHARE:
        return CheckResult("quality", False,
                           f"garbled: letters {letters:.0%} (min {MIN_LETTER_SHARE:.0%}), "
                           f"word-like tokens {wordlike:.0%} (min {MIN_WORDLIKE_SHARE:.0%}), "
                           f"replacement chars {replacement:.1%}")
    ocr = sum(1 for p in doc.pages if p.ocr)
    reason = f"{len(chars)} characters, letters {letters:.0%}, word-like {wordlike:.0%}"
    if ocr:
        reason += f", {ocr} OCR pages"
    return CheckResult("quality", True, reason)


# ---------------------------------------------------------------------------- completeness

def check_completeness(meta: DocMeta, doc: Document | None, raw: bytes) -> CheckResult:
    problems: list[str] = []
    missing = [name for name, value in (("source", meta.source), ("title", meta.title),
                                        ("version/date", meta.effective_version),
                                        ("page count", meta.pages)) if value in (None, "")]
    if missing:
        problems.append("missing " + ", ".join(missing))
    suffix = meta.file.suffix.lower()
    if suffix == ".pdf":
        if doc is not None and meta.pages is not None and len(doc.pages) != meta.pages:
            problems.append(f"page count mismatch: declared {meta.pages}, "
                            f"extracted {len(doc.pages)}")
        if b"%%EOF" not in raw[-2048:]:
            problems.append("truncated: no %%EOF marker at the end of the PDF")
    elif suffix in {".md", ".markdown", ".txt"} and doc is not None:
        lines = [ln.strip() for ln in _text(doc).splitlines() if ln.strip()]
        last = lines[-1] if lines else ""
        if last and not _STRUCTURAL.match(last) and not _SENTENCE_END.search(last):
            problems.append(f"truncated: text ends mid-sentence (\"...{last[-40:]}\")")
    if problems:
        return CheckResult("completeness", False, "; ".join(problems))
    reason = "metadata complete"
    if meta.inferred:
        reason += f" (inferred: {', '.join(meta.inferred)})"
    return CheckResult("completeness", True, reason)


# ---------------------------------------------------------------------------- recency

def check_recency(meta: DocMeta, registry: Registry,
                  seen_in_batch: dict[tuple[str, str], str], sha256: str = "") -> CheckResult:
    version = meta.effective_version
    if version is None:
        return CheckResult("recency", True, "no version or date to compare")
    earlier = seen_in_batch.get((meta.doc_id, version))
    if earlier is not None:
        kind = "repeated" if earlier == sha256 else "conflict"
        return CheckResult("recency", False,
                           f"{kind}: {meta.doc_id}@{version} already arrived in this batch"
                           + (" with different content" if kind == "conflict" else ""))
    current = registry.current_version(meta.doc_id)
    if current is None:
        return CheckResult("recency", True, f"first version of {meta.doc_id}")
    if version_key(version) > version_key(current):
        return CheckResult("recency", True,
                           f"newer than the current version: supersedes {current}")
    if version_key(version) == version_key(current):
        return CheckResult("recency", True, f"same version as the current one ({current})")
    return CheckResult("recency", False,
                       f"stale: a newer version {current} of {meta.doc_id} is already current")


# ---------------------------------------------------------------------------- uniqueness

def _cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def check_uniqueness(meta: DocMeta, sha256: str, text_sha256: str, vector: list[float] | None,
                     registry: Registry, seen: list[SeenDoc],
                     near_threshold: float) -> CheckResult:
    others = [SeenDoc(doc_id, r.sha256, r.text_sha256, r.doc_vector)
              for doc_id, _, r in registry.records()] + list(seen)
    others = [o for o in others if o.doc_id != meta.doc_id]      # versions of one lineage
    for other in others:
        if sha256 and other.sha256 == sha256:
            return CheckResult("uniqueness", False,
                               f"exact duplicate of {other.doc_id} (same file bytes)")
        if text_sha256 and other.text_sha256 == text_sha256:
            return CheckResult("uniqueness", False,
                               f"exact duplicate of {other.doc_id} (same text)")
    best: tuple[float, str] | None = None
    if vector:
        for other in others:
            if other.vector:
                score = _cosine(vector, other.vector)
                if best is None or score > best[0]:
                    best = (score, other.doc_id)
    if best is not None and best[0] >= near_threshold:
        return CheckResult("uniqueness", False,
                           f"near-duplicate of {best[1]} (cosine {best[0]:.3f} >= "
                           f"{near_threshold})")
    if best is not None:
        return CheckResult("uniqueness", True,
                           f"unique (closest: {best[1]}, cosine {best[0]:.3f})")
    return CheckResult("uniqueness", True, "unique")


def doc_vector(doc: Document, embed: Callable[[list[str]], list[list[float]]]) -> list[float]:
    """Mean of up to MAX_WINDOWS evenly spaced WINDOW_CHARS windows, L2-normalised."""
    text = " ".join(_text(doc).split())
    if not text:
        return []
    if len(text) <= WINDOW_CHARS:
        windows = [text]
    else:
        n = min(MAX_WINDOWS, math.ceil(len(text) / WINDOW_CHARS))
        span = len(text) - WINDOW_CHARS
        windows = [text[round(i * span / (n - 1)):][:WINDOW_CHARS] for i in range(n)]
    vectors = embed(windows)
    mean = [sum(col) / len(vectors) for col in zip(*vectors)]
    norm = math.sqrt(sum(v * v for v in mean))
    return [v / norm for v in mean] if norm else mean


# ---------------------------------------------------------------------------- verdict

def verify(meta: DocMeta, doc: Document | None, error: str | None, raw: bytes,
           registry: Registry, seen: list[SeenDoc], seen_in_batch: dict[tuple[str, str], str],
           vector: list[float] | None, near_threshold: float) -> Verdict:
    sha = sha256_bytes(raw)
    text_sha = normalised_text_sha256(doc) if doc is not None else ""
    recency = check_recency(meta, registry, seen_in_batch, sha)
    checks = [
        check_quality(doc, error),
        check_completeness(meta, doc, raw),
        recency,
        check_uniqueness(meta, sha, text_sha, vector, registry, seen, near_threshold),
    ]
    if not all(c.passed for c in checks):
        action = "quarantine"
    elif "supersedes " in recency.reason:
        action = "supersede:" + recency.reason.rsplit("supersedes ", 1)[1]
    else:
        action = "index"
    return Verdict(file=meta.file.name, doc_id=meta.doc_id, version=meta.effective_version,
                   checks=checks, action=action, inferred=list(meta.inferred))


def _cell(result: CheckResult) -> str:
    reason = result.reason.replace("|", "/")
    return f"pass: {reason}" if result.passed else f"**FAIL**: {reason}"


def write_report(verdicts: list[Verdict], run_id: str, out_dir: Path) -> tuple[Path, Path]:
    """verification-<run_id>.json and .md: one row per document, one column per check."""
    out_dir.mkdir(parents=True, exist_ok=True)
    failures = {name: 0 for name in CHECKS}
    documents = []
    for v in verdicts:
        for c in v.checks:
            failures[c.check] += 0 if c.passed else 1
        documents.append({
            "file": v.file, "doc_id": v.doc_id, "version": v.version, "action": v.action,
            "passed": v.passed, "inferred": v.inferred,
            "checks": {c.check: {"passed": c.passed, "reason": c.reason} for c in v.checks},
        })
    summary = {"checked": len(verdicts),
               "passed": sum(1 for v in verdicts if v.passed),
               "quarantined": sum(1 for v in verdicts if v.action == "quarantine"),
               "unchanged": sum(1 for v in verdicts if v.action == "unchanged"),
               "failures_by_check": failures}
    json_path = out_dir / f"verification-{run_id}.json"
    json_path.write_text(json.dumps({"run_id": run_id, "summary": summary,
                                     "documents": documents}, indent=2), encoding="utf-8")
    lines = [f"# Verification report, run {run_id}", "",
             f"{summary['checked']} documents: {summary['passed']} passed, "
             f"{summary['quarantined']} quarantined, {summary['unchanged']} unchanged. "
             "Failures by check: "
             + ", ".join(f"{k} {n}" for k, n in failures.items()) + ".", "",
             "| File | doc_id@version | quality | completeness | recency | uniqueness | Action |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for v in verdicts:
        cells = {c.check: _cell(c) for c in v.checks}
        lines.append(f"| {v.file} | {v.doc_id}@{v.version} | "
                     + " | ".join(cells.get(name, "") for name in CHECKS)
                     + f" | {v.action} |")
    md_path = out_dir / f"verification-{run_id}.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path
