#!/usr/bin/env python3
"""Check eval/golden.jsonl against the assignment's rules (Part B, "Golden set").

    python eval/check_golden.py                 # exit 0 when every rule holds, 1 otherwise

Rules: at least 25 questions; at least 15 answerable with a ground-truth document and
page; at least 5 unanswerable (no relevant documents: the right behaviour is to abstain);
at least 5 hard; at least 8 written by hand by the group (author "human"); at least 8
synthetic questions reviewed by hand (reviewed_by set); unique ids; every doc_id is one
the corpus knows (Batch A sources.yaml or Batch B).

The measured runs (eval/suite.py) only start once this passes: every reported number has
to come from the final golden set.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import yaml  # type: ignore[import-untyped]

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "eval" / "golden.jsonl"

MIN_TOTAL, MIN_ANSWERABLE, MIN_UNANSWERABLE, MIN_HARD = 25, 15, 5, 5
MIN_HUMAN, MIN_REVIEWED = 8, 8
TYPES = {"answerable", "unanswerable", "hard"}


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if line and not line.startswith("//"):
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SystemExit(f"{path}:{n}: not JSON: {exc}") from exc
    return rows


def known_doc_ids() -> set[str]:
    """doc_ids from corpus/sources.yaml (Batch A) and Batch B's sidecars and front matter."""
    docs: set[str] = set()
    sources = yaml.safe_load((ROOT / "corpus" / "sources.yaml").read_text(encoding="utf-8"))
    docs |= {d["doc_id"] for d in sources.get("documents", []) if d.get("doc_id")}
    batch_b = ROOT / "batches" / "batch-b"
    for side in batch_b.glob("*.meta.json"):
        docs.add(json.loads(side.read_text(encoding="utf-8"))["doc_id"])
    for md in batch_b.glob("*.md"):
        for line in md.read_text(encoding="utf-8").splitlines()[:8]:
            if line.startswith("doc_id:"):
                docs.add(line.split(":", 1)[1].strip())
    return docs


def check(golden: list[dict], known_docs: set[str]) -> list[str]:
    problems: list[str] = []
    types = Counter(q.get("type") for q in golden)
    if len(golden) < MIN_TOTAL:
        problems.append(f"{len(golden)} questions; at least {MIN_TOTAL} questions are required")
    if types["answerable"] < MIN_ANSWERABLE:
        problems.append(f"{types['answerable']} answerable; at least {MIN_ANSWERABLE} required")
    if types["unanswerable"] < MIN_UNANSWERABLE:
        problems.append(f"{types['unanswerable']} unanswerable; at least {MIN_UNANSWERABLE} "
                        "required")
    if types["hard"] < MIN_HARD:
        problems.append(f"{types['hard']} hard; at least {MIN_HARD} required")
    human = sum(1 for q in golden if q.get("author") == "human")
    if human < MIN_HUMAN:
        problems.append(f"{human} written by hand (author: human); at least {MIN_HUMAN} "
                        "required: the group writes these, see eval/HAND-WORK.md")
    reviewed = sum(1 for q in golden if q.get("author") == "synthetic" and q.get("reviewed_by"))
    if reviewed < MIN_REVIEWED:
        problems.append(f"{reviewed} synthetic questions reviewed by hand (reviewed_by set); "
                        f"at least {MIN_REVIEWED} required, see eval/HAND-WORK.md")
    for qid, n in Counter(q.get("id") for q in golden).items():
        if n > 1:
            problems.append(f"duplicate id {qid} ({n} times)")
    for q in golden:
        qid = q.get("id")
        if q.get("type") not in TYPES:
            problems.append(f"{qid}: type must be one of {sorted(TYPES)}")
        if q.get("author") not in {"human", "synthetic"}:
            problems.append(f"{qid}: author must be human or synthetic")
        relevant = q.get("relevant") or []
        if q.get("type") == "unanswerable" and relevant:
            problems.append(f"{qid}: an unanswerable question has no relevant documents")
        if q.get("type") in {"answerable", "hard"} and not relevant:
            problems.append(f"{qid}: needs at least one relevant {{doc_id, page}}")
        for rel in relevant:
            if rel.get("doc_id") not in known_docs:
                problems.append(f"{qid}: unknown doc_id {rel.get('doc_id')!r}")
            if not isinstance(rel.get("page"), int):
                problems.append(f"{qid}: relevant entry needs an integer page")
    return problems


def main() -> int:
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else GOLDEN
    golden = load_jsonl(path)
    problems = check(golden, known_doc_ids())
    types = Counter(q.get("type") for q in golden)
    authors = Counter(q.get("author") for q in golden)
    print(f"{path}: {len(golden)} questions, {dict(types)}, {dict(authors)}, "
          f"{sum(1 for q in golden if q.get('reviewed_by'))} reviewed")
    for problem in problems:
        print(f"  - {problem}")
    print("OK" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
