"""The ingestion Job (A1 + A2): verify, then update the lake and every registered collection.

    python -m pipeline.ingest --batch batch-a              # fetched corpus (initContainer)
    python -m pipeline.ingest --batch batch-b              # an uploaded batch
    python -m pipeline.ingest --delete <doc_id>
    python -m pipeline.ingest --rollback <doc_id> [--to <version>]
    python -m pipeline.ingest --reindex-from-lake --release release-v2

This Job is the only writer of the vector store (spec 5.10). A batch run, under the lake
lock, in (doc_id, version) order:

1. **unchanged** - same doc_id and bytes as a registry version that every registered
   collection already holds: skipped before extraction, 0 chunks embedded.
2. otherwise extract, infer missing metadata, verify (four checks). A fail is moved to
   /lake/quarantine/<run>/ with a reason file and is not indexed.
3. **new / changed** - chunked and embedded per collection with that collection's release
   settings; a changed doc_id@version replaces only its own chunks.
4. **superseded** - a newer version archives the current one: files to /lake/archive,
   chunk status "archived" in every collection (excluded from retrieval by metadata).
5. **deleted** - a registry version whose origin is this batch and whose bytes are no
   longer in the batch's inbox loses every chunk; its files go to /lake/deleted/<run>/.

The inbox is the batch's declared content: accepted files stay there (that is how the
next run knows they are unchanged), failed files are moved out to quarantine.

At the end the chunk count per doc_id is read back from Chroma and compared with the
registry; a doc_id that Chroma holds and the registry does not is an orphan and fails
the Job (exit 1).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .chunk import chunk
from .clean import clean
from .collection_index import CollectionIndex
from .config import IndexerSettings, get_settings
from .embed import embed as default_embed
from .extract import extract
from .lake import Lake, Registry, VersionRecord, write_json_atomic
from .meta import DocMeta, infer_missing, load_declared, version_key
from .models import Chunk, Document
from .releases import Release, load_releases
from .verify import (
    CHECKS,
    CheckResult,
    SeenDoc,
    Verdict,
    doc_vector,
    normalised_text_sha256,
    sha256_bytes,
    verify,
    write_report,
)

EmbedFn = Callable[[list[str], IndexerSettings], list[list[float]]]
OUTCOMES = ("new", "changed", "unchanged", "superseded", "quarantined", "deleted", "restored")
SKIP_NAMES = {"_index.json", "manifest.md", "readme.md", "readme.txt"}


def log(msg: str, **fields: object) -> None:
    print(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                      "logger": "rahbar.ingest", "msg": msg, **fields}, default=str), flush=True)


@dataclass
class RunReport:
    run_id: str
    mode: str
    batch: str | None
    outcomes: dict[str, list[str]] = field(default_factory=lambda: {o: [] for o in OUTCOMES})
    chunks_embedded: dict[str, int] = field(default_factory=dict)
    chunks_deleted: dict[str, int] = field(default_factory=dict)
    chunks_by_doc_id: dict[str, dict[str, int]] = field(default_factory=dict)
    orphans: dict[str, list[str]] = field(default_factory=dict)
    verification_report: str | None = None


# ------------------------------------------------------------------------------ helpers

def _indexes(lake: Lake, releases: list[Release], client: Any,
             register_live: bool) -> list[CollectionIndex]:
    """Every registered collection; when none is registered yet, the live release's."""
    all_indexes = [CollectionIndex(client, r, lake.index_file(r.collection)) for r in releases]
    registered = [ix for ix in all_indexes if ix.registered]
    if registered or not register_live:
        return registered
    live = os.environ.get("LIVE_RELEASE", "release-v1")
    chosen = [ix for ix in all_indexes if ix.release.name == live] or all_indexes[:1]
    return chosen


def _inbox_files(inbox: Path) -> list[Path]:
    if not inbox.is_dir():
        return []
    return sorted(p for p in inbox.iterdir()
                  if p.is_file() and not p.name.startswith(".")
                  and p.name.lower() not in SKIP_NAMES
                  and not p.name.endswith((".meta.json", ".reason.json")))


def _index_entries(inbox: Path) -> dict[str, dict]:
    path = inbox / "_index.json"
    if not path.exists():
        return {}
    return {e["file"]: e for e in json.loads(path.read_text(encoding="utf-8")) if "file" in e}


def _order(meta: DocMeta) -> tuple[str, tuple[int, ...]]:
    return meta.doc_id, version_key(meta.effective_version or "")


def _find_by_sha(registry: Registry, doc_id: str, sha: str) -> tuple[str, VersionRecord] | None:
    for version, record in registry.docs.get(doc_id, {}).items():
        if record.sha256 == sha:
            return version, record
    return None


def _extract(path: Path) -> tuple[Document | None, str | None]:
    try:
        return clean(extract(str(path), "unknown", False)), None
    except Exception as exc:          # corrupt or truncated: the quality check reports it
        return None, f"{type(exc).__name__}: {exc}"


def _chunks_for(doc: Document, release: Release, run_id: str, status: str) -> list[Chunk]:
    pieces = chunk(doc, release.chunk_size, release.chunk_overlap)
    for piece in pieces:
        piece.status = status
        piece.superseded = status == "archived"
        piece.ingest_run = run_id
    return pieces


def _write(ix: CollectionIndex, doc: Document, sha: str, base: IndexerSettings, run_id: str,
           status: str, embed: EmbedFn) -> tuple[int, int]:
    pieces = _chunks_for(doc, ix.release, run_id, status)
    if not pieces:
        return 0, 0
    vectors = embed([p.text for p in pieces], ix.release.settings(base))
    written = ix.write_version(doc.doc_id, doc.doc_version, sha, pieces, vectors)
    return written, len(vectors[0])


def _move_dir(src: Path, dest: Path) -> None:
    if not src.exists():
        return
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dest))


def _finish(lake: Lake, registry: Registry, indexes: list[CollectionIndex], report: RunReport,
            touched: dict[str, int]) -> RunReport:
    known = set(registry.docs)
    for ix in indexes:
        name = ix.release.collection
        if touched.get(name) or not ix.collection().metadata.get("index_generation"):
            extra = {"dimension": touched[name]} if touched.get(name, 0) > 1 else {}
            ix.touch_generation(extra)
        report.chunks_by_doc_id[name] = ix.counts_by_doc_id()
        report.orphans[name] = ix.orphans(known)
        report.chunks_embedded.setdefault(name, 0)
        report.chunks_deleted.setdefault(name, 0)
    log("run finished", run_id=report.run_id, mode=report.mode, batch=report.batch,
        **{k: v for k, v in report.outcomes.items() if v},
        chunks_embedded=report.chunks_embedded, chunks_deleted=report.chunks_deleted,
        orphans=report.orphans)
    return report


def _remove_version(lake: Lake, registry: Registry, indexes: list[CollectionIndex],
                    doc_id: str, version: str, run_id: str, report: RunReport,
                    touched: dict[str, int]) -> None:
    """Delete one version everywhere; if it was current, the newest archived version of
    the same doc_id becomes current again."""
    record = registry.docs[doc_id].pop(version)
    for ix in indexes:
        removed = ix.delete_doc(doc_id, version)
        report.chunks_deleted[ix.release.collection] = \
            report.chunks_deleted.get(ix.release.collection, 0) + removed
        touched[ix.release.collection] = touched.get(ix.release.collection, 0) or 1
    folder = (lake.current_dir if record.status == "current" else lake.archive_dir)(doc_id, version)
    if folder.exists():
        for f in folder.iterdir():
            lake.move(f, lake.deleted_dir(run_id))
        shutil.rmtree(folder, ignore_errors=True)
    report.outcomes["deleted"].append(f"{doc_id}@{version}")
    if record.status == "current" and registry.docs[doc_id]:
        newest = max(registry.docs[doc_id], key=version_key)
        _set_current(lake, registry, indexes, doc_id, newest)
        report.outcomes["restored"].append(f"{doc_id}@{newest}")
    if not registry.docs[doc_id]:
        del registry.docs[doc_id]


def _set_current(lake: Lake, registry: Registry, indexes: list[CollectionIndex], doc_id: str,
                 version: str) -> None:
    """Make `version` the only current version of doc_id: files and chunk status follow."""
    for other, record in registry.docs[doc_id].items():
        status = "current" if other == version else "archived"
        if record.status == status:
            continue
        if status == "archived":
            _move_dir(lake.current_dir(doc_id, other), lake.archive_dir(doc_id, other))
            folder = lake.archive_dir(doc_id, other)
        else:
            _move_dir(lake.archive_dir(doc_id, other), lake.current_dir(doc_id, other))
            folder = lake.current_dir(doc_id, other)
        record.status = status
        files = sorted(folder.iterdir()) if folder.exists() else []
        if files:
            record.file = lake.relative(files[0])
        for ix in indexes:
            ix.set_status(doc_id, other, "active" if status == "current" else "archived")


# ------------------------------------------------------------------------------ batch

def run_batch(lake: Lake, batch: str, releases: list[Release], client: Any,
              base: IndexerSettings, run_id: str, embed: EmbedFn = default_embed) -> RunReport:
    near_threshold = float(os.environ.get("NEAR_DUP_THRESHOLD", "0.95"))
    report = RunReport(run_id=run_id, mode="batch", batch=batch)
    touched: dict[str, int] = {}
    with lake.lock():
        registry = lake.load_registry()
        indexes = _indexes(lake, releases, client, register_live=True)
        inbox = lake.inbox(batch)
        entries = _index_entries(inbox)
        metas = sorted((load_declared(p, batch, entries) for p in _inbox_files(inbox)), key=_order)
        log("batch started", run_id=run_id, batch=batch, documents=len(metas),
            collections=[ix.release.collection for ix in indexes])
        verdicts: list[Verdict] = []
        seen: list[SeenDoc] = []
        seen_in_batch: dict[tuple[str, str], str] = {}
        present: set[str] = set()

        for meta in metas:
            raw = meta.file.read_bytes()
            sha = sha256_bytes(raw)
            present.add(sha)
            known = _find_by_sha(registry, meta.doc_id, sha)
            if known and all(ix.has(meta.doc_id, known[0], sha) for ix in indexes):
                version, record = known
                seen_in_batch[(meta.doc_id, version)] = sha
                verdicts.append(Verdict(
                    file=meta.file.name, doc_id=meta.doc_id, version=version,
                    checks=[CheckResult(c, True, f"unchanged since run {record.verified_run}")
                            for c in CHECKS], action="unchanged", inferred=record.inferred))
                report.outcomes["unchanged"].append(f"{meta.doc_id}@{version}")
                continue

            doc, error = _extract(meta.file)
            meta = infer_missing(meta, doc, raw)
            version = meta.effective_version
            vector = None
            if doc is not None and any(p.text.strip() for p in doc.pages):
                vector = doc_vector(doc, lambda texts: embed(texts, base))
            verdict = verify(meta, doc, error, raw, registry, seen, seen_in_batch, vector,
                             near_threshold)
            verdicts.append(verdict)
            if version is not None:
                seen_in_batch.setdefault((meta.doc_id, version), sha)
            key = f"{meta.doc_id}@{version}"

            if verdict.action == "quarantine" or doc is None or version is None:
                dest = lake.quarantine_dir(run_id)
                lake.move(meta.file, dest)
                side = meta.file.with_name(meta.file.name + ".meta.json")
                if side.exists():
                    lake.move(side, dest)
                write_json_atomic(dest / f"{meta.file.name}.reason.json", {
                    "file": meta.file.name, "doc_id": meta.doc_id, "version": version,
                    "run_id": run_id,
                    "checks": {c.check: {"passed": c.passed, "reason": c.reason}
                               for c in verdict.checks}})
                report.outcomes["quarantined"].append(key)
                log("quarantined", file=meta.file.name, doc_id=meta.doc_id, version=version,
                    failed=[c.check for c in verdict.checks if not c.passed])
                continue

            doc.doc_id, doc.title, doc.doc_version = meta.doc_id, meta.title or "", version
            changed = version in registry.docs.get(meta.doc_id, {})
            for ix in indexes:
                if ix.has(meta.doc_id, version, sha):
                    continue
                written, dim = _write(ix, doc, sha, base, run_id, "active", embed)
                name = ix.release.collection
                report.chunks_embedded[name] = report.chunks_embedded.get(name, 0) + written
                touched[name] = dim or touched.get(name, 0) or 1

            target = lake.current_dir(meta.doc_id, version)
            if target.exists():
                shutil.rmtree(target)
            target.mkdir(parents=True)
            stored = target / meta.file.name
            shutil.copy2(meta.file, stored)
            registry.docs.setdefault(meta.doc_id, {})[version] = VersionRecord(
                sha256=sha, text_sha256=normalised_text_sha256(doc), status="archived",
                title=meta.title or "", source=meta.source or "", pages=meta.pages or 0,
                origin_batch=batch, file=lake.relative(stored), doc_vector=vector,
                verified_run=run_id, inferred=list(meta.inferred))
            previous = registry.current_version(meta.doc_id)
            if previous is None or version_key(version) >= version_key(previous):
                if previous not in (None, version):
                    report.outcomes["superseded"].append(f"{meta.doc_id}@{previous}")
                registry.docs[meta.doc_id][version].status = "archived" \
                    if previous not in (None, version) else "current"
                _set_current(lake, registry, indexes, meta.doc_id, version)
            report.outcomes["changed" if changed else "new"].append(key)
            seen.append(SeenDoc(meta.doc_id, sha, normalised_text_sha256(doc), vector))
            lake.save_registry(registry)
            log("indexed", doc_id=meta.doc_id, version=version, action=verdict.action,
                changed=changed)

        for doc_id, version, record in list(registry.records()):
            if record.origin_batch == batch and record.sha256 not in present:
                _remove_version(lake, registry, indexes, doc_id, version, run_id, report,
                                touched)
        lake.save_registry(registry)
        json_path, _ = write_report(verdicts, run_id, lake.reports_dir())
        report.verification_report = lake.relative(json_path)
        return _finish(lake, registry, indexes, report, touched)


# ------------------------------------------------------------------------------ other modes

def run_delete(lake: Lake, doc_id: str, releases: list[Release], client: Any,
               base: IndexerSettings, run_id: str) -> RunReport:
    report = RunReport(run_id=run_id, mode="delete", batch=None)
    touched: dict[str, int] = {}
    with lake.lock():
        registry = lake.load_registry()
        indexes = _indexes(lake, releases, client, register_live=False)
        shas = {r.sha256 for r in registry.docs.get(doc_id, {}).values()}
        for inbox in (lake.root / "inbox").glob("*"):           # so it does not come back
            for path in _inbox_files(inbox):
                if sha256_bytes(path.read_bytes()) in shas:
                    lake.move(path, lake.deleted_dir(run_id))
        for version in sorted(registry.docs.get(doc_id, {}), key=version_key):
            registry.docs[doc_id][version].status = "archived"       # no promotion on delete
            _remove_version(lake, registry, indexes, doc_id, version, run_id, report, touched)
        for ix in indexes:                       # chunks the registry never knew about
            extra = ix.delete_doc(doc_id)
            report.chunks_deleted[ix.release.collection] = \
                report.chunks_deleted.get(ix.release.collection, 0) + extra
        lake.save_registry(registry)
        return _finish(lake, registry, indexes, report, touched)


def run_rollback(lake: Lake, doc_id: str, to_version: str | None, releases: list[Release],
                 client: Any, base: IndexerSettings, run_id: str) -> RunReport:
    """Make an archived version current again (the newest archived one by default, or
    `to_version`, which may also be newer: that is a roll forward). Nothing is
    re-embedded: only files and chunk status move."""
    report = RunReport(run_id=run_id, mode="rollback", batch=None)
    with lake.lock():
        registry = lake.load_registry()
        indexes = _indexes(lake, releases, client, register_live=False)
        versions = registry.docs.get(doc_id)
        if not versions:
            raise SystemExit(f"{doc_id} is not in the registry")
        current = registry.current_version(doc_id)
        archived = [v for v, r in versions.items() if r.status == "archived"]
        target = to_version or (max(archived, key=version_key) if archived else None)
        if target is None or target not in versions or target == current:
            raise SystemExit(f"no archived version of {doc_id} to restore "
                             f"(current {current}, archived {archived})")
        _set_current(lake, registry, indexes, doc_id, target)
        report.outcomes["restored"].append(f"{doc_id}@{target}")
        if current:
            report.outcomes["superseded"].append(f"{doc_id}@{current}")
        lake.save_registry(registry)
        return _finish(lake, registry, indexes, report, {ix.release.collection: 1
                                                         for ix in indexes})


def run_reindex(lake: Lake, release_name: str, releases: list[Release], client: Any,
                base: IndexerSettings, run_id: str, embed: EmbedFn = default_embed) -> RunReport:
    """Build (and register) one release's collection from the verified documents in the
    lake, current and archived, with that release's chunking and embedder."""
    report = RunReport(run_id=run_id, mode="reindex", batch=None)
    release = next((r for r in releases if r.name == release_name), None)
    if release is None:
        raise SystemExit(f"release {release_name} is not mounted under /releases")
    touched: dict[str, int] = {}
    with lake.lock():
        registry = lake.load_registry()
        ix = CollectionIndex(client, release, lake.index_file(release.collection))
        if not ix.registered:
            try:
                client.delete_collection(release.collection)     # start clean
            except Exception:
                pass
        name = release.collection
        for doc_id, version, record in sorted(registry.records()):
            status = "active" if record.status == "current" else "archived"
            if ix.has(doc_id, version, record.sha256):
                ix.set_status(doc_id, version, status)
                continue
            doc, error = _extract(lake.root / record.file)
            if doc is None:
                raise SystemExit(f"{record.file} no longer extracts: {error}")
            doc.doc_id, doc.title, doc.doc_version = doc_id, record.title, version
            written, dim = _write(ix, doc, record.sha256, base, run_id, status, embed)
            report.chunks_embedded[name] = report.chunks_embedded.get(name, 0) + written
            touched[name] = dim or touched.get(name, 0) or 1
            report.outcomes["new"].append(f"{doc_id}@{version}")
        if not ix.registered:                       # an empty lake still registers
            ix._save()
        return _finish(lake, registry, [ix], report, touched)


# ------------------------------------------------------------------------------ reports + CLI

def write_run_report(report: RunReport, lake: Lake) -> tuple[Path, Path]:
    out = lake.reports_dir()
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / f"ingest-{report.run_id}.json"
    json_path.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    lines = [f"# Ingest report, run {report.run_id} ({report.mode}"
             + (f", batch {report.batch}" if report.batch else "") + ")", "",
             "| Outcome | Count | Documents |", "| --- | ---: | --- |"]
    for name in OUTCOMES:
        docs = report.outcomes.get(name, [])
        lines.append(f"| {name} | {len(docs)} | {', '.join(docs)} |")
    lines += ["", "| Collection | Chunks embedded | Chunks deleted | Orphans |",
              "| --- | ---: | ---: | --- |"]
    for name in sorted(report.chunks_by_doc_id):
        lines.append(f"| {name} | {report.chunks_embedded.get(name, 0)} | "
                     f"{report.chunks_deleted.get(name, 0)} | "
                     f"{', '.join(report.orphans.get(name, [])) or 'none'} |")
    for name, counts in sorted(report.chunks_by_doc_id.items()):
        lines += ["", f"Chunks by doc_id in {name} (read back from Chroma):", "",
                  "| doc_id | chunks |", "| --- | ---: |"]
        lines += [f"| {doc_id} | {n} |" for doc_id, n in counts.items()]
    md_path = out / f"ingest-{report.run_id}.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="RAHBAR ingestion Job (verify + update).")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--batch", default=None, help="ingest /lake/inbox/<batch>")
    mode.add_argument("--delete", metavar="DOC_ID")
    mode.add_argument("--rollback", metavar="DOC_ID")
    mode.add_argument("--reindex-from-lake", action="store_true")
    parser.add_argument("--to", metavar="VERSION", help="with --rollback: the version to restore")
    parser.add_argument("--release", help="with --reindex-from-lake: the release to build")
    args = parser.parse_args(argv)

    from .run import wait_for_chroma

    settings = get_settings()
    run_id = os.environ.get("RUN_ID") or time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    lake = Lake(Path(settings.lake_root))
    releases = load_releases(Path(settings.releases_root))
    if not releases:                        # local runs without mounted releases
        releases = [Release("base", settings.collection, settings.embed_model,
                            settings.embed_provider, settings.embed_model,
                            settings.chunk_size, settings.chunk_overlap)]
    log("ingest starting", run_id=run_id, releases=[r.name for r in releases],
        pod=os.environ.get("HOSTNAME", "-"))
    client = wait_for_chroma(settings)
    if args.delete:
        report = run_delete(lake, args.delete, releases, client, settings, run_id)
    elif args.rollback:
        report = run_rollback(lake, args.rollback, args.to, releases, client, settings, run_id)
    elif args.reindex_from_lake:
        if not args.release:
            parser.error("--reindex-from-lake needs --release")
        report = run_reindex(lake, args.release, releases, client, settings, run_id)
    else:
        batch = args.batch or os.environ.get("BATCH", "batch-a")
        report = run_batch(lake, batch, releases, client, settings, run_id)
    json_path, md_path = write_run_report(report, lake)
    print(md_path.read_text(encoding="utf-8"), flush=True)
    if report.verification_report:
        print((lake.root / report.verification_report).with_suffix(".md")
              .read_text(encoding="utf-8"), flush=True)
    orphans = {k: v for k, v in report.orphans.items() if v}
    if orphans:
        log("orphan chunks found", orphans=orphans)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
