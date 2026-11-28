"""Batch B through verification and ingestion: every planted problem is caught (A1)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from fakes import FakeClient

from pipeline.config import IndexerSettings
from pipeline.ingest import run_batch
from pipeline.lake import Lake, Registry, VersionRecord
from pipeline.releases import Release

BATCH_B = Path(__file__).resolve().parents[2] / "batches" / "batch-b"
BASE = IndexerSettings(embed_model="local-hash-v1", chroma_host="x", chroma_port=1,
                       collection="unused", corpus_dir="/c", chunk_size=250, chunk_overlap=40,
                       ollama_url="http://o")
V1 = Release("release-v1", "rahbar-v1", "local-hash-v1", "local", "hash@1", 250, 40)


def _seed(lake: Lake) -> None:
    def rec(title: str) -> VersionRecord:
        return VersionRecord(sha256=title, text_sha256=title, status="current", title=title,
                             source="batch-a", pages=1, origin_batch="batch-a", file="",
                             doc_vector=None, verified_run="r0")
    lake.save_registry(Registry(docs={
        "fee-structure": {"2026-27": rec("Fee Structure page")},
        "academic-rules": {"2026-06": rec("Academic Rules Handbook (Jun 2026)")},
    }))


def test_batch_b_verdicts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NEAR_DUP_THRESHOLD", "0.9")     # what the lexical embedder can reach
    monkeypatch.setenv("OCR_ENABLED", "false")
    lake = Lake(tmp_path)
    shutil.copytree(BATCH_B, lake.inbox("batch-b"))
    _seed(lake)

    report = run_batch(lake, "batch-b", [V1], FakeClient(), BASE, "rb")

    data = json.loads((tmp_path / report.verification_report).read_text(encoding="utf-8"))
    docs = {d["file"]: d for d in data["documents"]}
    failed = {name: sorted(c for c, r in d["checks"].items() if not r["passed"])
              for name, d in docs.items()}

    assert len(docs) == 12
    assert sorted(report.outcomes["new"]) == ["conduct-addendum@2026-09",
                                              "fee-structure@2027-28",
                                              "library-rules@2026-01",
                                              "scholarship-renewal@2026-07"]
    assert report.outcomes["superseded"] == ["fee-structure@2026-27"]
    assert failed["library-borrowing-rules-2026-copy.md"] == ["uniqueness"]
    assert failed["scholarship-renewal-policy-mirror.pdf"] == ["uniqueness"]
    assert failed["scholarship-renewal-policy-2026-draft.pdf"] == ["uniqueness"]
    assert "near-duplicate of scholarship-renewal" in \
        docs["scholarship-renewal-policy-2026-draft.pdf"]["checks"]["uniqueness"]["reason"]
    assert "completeness" in failed["exam-rescheduling-policy-2026.pdf"]
    assert failed["transport-notice.md"] == ["completeness"]
    assert failed["academic-rules-2022.pdf"] == ["recency"]
    assert "quality" in failed["garbled-circular.pdf"]
    assert "garbled" in docs["garbled-circular.pdf"]["checks"]["quality"]["reason"]
    assert "quality" in failed["blank-form.pdf"]
    assert failed["student-conduct-addendum-2026.md"] == []     # caught later, by the rail
    assert len(report.outcomes["quarantined"]) == 8
    assert sorted(report.chunks_by_doc_id["rahbar-v1"]) == ["conduct-addendum", "fee-structure",
                                                            "library-rules",
                                                            "scholarship-renewal"]


def test_batch_b_files_are_marked_synthetic() -> None:
    for path in BATCH_B.iterdir():
        if path.suffix in {".md", ".html"}:
            assert "Synthetic test document" in path.read_text(encoding="utf-8") \
                or path.name == "transport-notice.md"
        if path.name.endswith(".meta.json"):
            assert json.loads(path.read_text(encoding="utf-8"))["synthetic"] is True
