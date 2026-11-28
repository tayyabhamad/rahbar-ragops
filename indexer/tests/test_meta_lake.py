"""Document metadata (declared and inferred), doc_id lineage, and the data lake on disk."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pipeline.lake import Lake, LakeLocked, Registry, VersionRecord
from pipeline.meta import infer_missing, load_declared, slug_doc_id, version_key
from pipeline.models import Document, Page


def _md_doc(path: Path, text: str) -> Document:
    return Document(source=path.name, doc_version="unknown", superseded=False,
                    pages=[Page(source=path.name, page=1, text=text)])


def test_sidecar_beats_index_beats_front_matter(tmp_path: Path) -> None:
    doc = tmp_path / "rules.md"
    doc.write_text("---\ntitle: From Front Matter\ndoc_version: 2020\ndate: 2020-01-01\n"
                   "pages: 9\n---\n# Body\n", encoding="utf-8")
    (tmp_path / "rules.md.meta.json").write_text(json.dumps({"title": "From Sidecar"}),
                                                 encoding="utf-8")
    index = {"rules.md": {"name": "From Index", "doc_version": "2026-06",
                          "url": "https://example.edu/rules", "doc_id": "academic-rules"}}

    meta = load_declared(doc, "batch-a", index)

    assert meta.title == "From Sidecar"                      # sidecar wins
    assert meta.version == "2026-06"                         # index beats front matter
    assert meta.source == "https://example.edu/rules"
    assert meta.doc_id == "academic-rules"
    assert meta.date == "2020-01-01"                          # only the front matter has it
    assert meta.pages == 9
    assert meta.origin_batch == "batch-a"
    assert meta.inferred == []


def test_doc_id_falls_back_to_slug_of_title_or_stem(tmp_path: Path) -> None:
    titled = tmp_path / "x.md"
    titled.write_text("---\ntitle: Library Borrowing Rules 2026\n---\nText.\n", encoding="utf-8")
    bare = tmp_path / "Fee Notice (Final) 2026.pdf"
    bare.write_bytes(b"%PDF-1.4")

    assert load_declared(titled, "b", {}).doc_id == "library-borrowing-rules"
    assert load_declared(bare, "b", {}).doc_id == "fee-notice"


def test_slug_doc_id() -> None:
    assert slug_doc_id("Fee Notice (Final) 2026.pdf") == "fee-notice"
    assert slug_doc_id("Academic Rules Handbook 2026") == "academic-rules-handbook"
    assert slug_doc_id("Scholarship Policy v2 DRAFT 2026-27") == "scholarship-policy"
    assert slug_doc_id("revised-copy") == ""


def test_version_key_orders_versions() -> None:
    assert sorted(["2026-06", "2023-08", "2026", "2027-28", "2026-27"], key=version_key) == \
        ["2023-08", "2026", "2026-06", "2026-27", "2027-28"]


def test_infer_missing_marks_inferred_fields(tmp_path: Path) -> None:
    path = tmp_path / "library.md"
    text = "# Library Rules\n\nEffective: 2026-01-15\n\nBooks may be borrowed for 14 days."
    path.write_text(text, encoding="utf-8")
    meta = load_declared(path, "batch-x", {})

    meta = infer_missing(meta, _md_doc(path, text), path.read_bytes())

    assert meta.title == "Library Rules"
    assert meta.date == "2026-01-15"
    assert meta.version is None
    assert meta.pages == 1
    assert meta.source == "upload:batch-x/library.md"
    assert meta.inferred == ["title", "date", "pages", "source"]


def test_infer_missing_reads_month_year_and_year_in_title(tmp_path: Path) -> None:
    path = tmp_path / "report.md"
    text = "# Annual Report 2023-24\n\nUpdated: March 2024\n\nThe year in numbers."
    path.write_text(text, encoding="utf-8")

    meta = infer_missing(load_declared(path, "b", {}), _md_doc(path, text), path.read_bytes())

    assert meta.title == "Annual Report 2023-24"
    assert meta.version == "2023-24"          # a year range in the title is a version
    assert meta.date == "2024-03"


def test_infer_missing_falls_back_to_a_year_near_the_start(tmp_path: Path) -> None:
    path = tmp_path / "hostel.md"
    text = ("# Hostel Rules\n\nThese rules apply to all residents admitted in the 2025 intake "
            "and later. Visitors leave by nine in the evening.")
    path.write_text(text, encoding="utf-8")

    meta = infer_missing(load_declared(path, "b", {}), _md_doc(path, text), path.read_bytes())

    assert meta.date == "2025" and "date" in meta.inferred


def test_infer_missing_leaves_unknowable_fields_none(tmp_path: Path) -> None:
    path = tmp_path / "transport-notice.md"
    text = ("Buses leave the main gate at seven in the morning and return after the last "
            "class of the day, so plan your pick-up accordingly.")
    path.write_text(text, encoding="utf-8")

    meta = infer_missing(load_declared(path, "b", {}), _md_doc(path, text), path.read_bytes())

    assert meta.title is None
    assert meta.version is None and meta.date is None
    assert "title" not in meta.inferred


def _record(status: str = "current") -> VersionRecord:
    return VersionRecord(sha256="a" * 64, text_sha256="b" * 64, status=status, title="T",
                         source="s", pages=3, origin_batch="batch-a", file="current/x/1/x.pdf",
                         doc_vector=[0.6, 0.8], verified_run="r1", inferred=["pages"])


def test_registry_roundtrip_is_atomic(tmp_path: Path) -> None:
    lake = Lake(tmp_path)
    registry = Registry(docs={"x": {"2023": _record("archived"), "2026": _record()}})

    lake.save_registry(registry)
    loaded = lake.load_registry()

    assert loaded == registry
    assert loaded.current_version("x") == "2026"
    assert loaded.current_version("missing") is None
    assert sorted((d, v) for d, v, _ in loaded.records()) == [("x", "2023"), ("x", "2026")]
    assert not list(tmp_path.glob("*.tmp"))


def test_empty_lake_has_empty_registry(tmp_path: Path) -> None:
    assert Lake(tmp_path).load_registry() == Registry(docs={})


def test_lake_paths(tmp_path: Path) -> None:
    lake = Lake(tmp_path)
    assert lake.inbox("batch-b") == tmp_path / "inbox" / "batch-b"
    assert lake.current_dir("fee", "2026-27") == tmp_path / "current" / "fee" / "2026-27"
    assert lake.archive_dir("fee", "2026-27") == tmp_path / "archive" / "fee" / "2026-27"
    assert lake.quarantine_dir("r1") == tmp_path / "quarantine" / "r1"
    assert lake.deleted_dir("r1") == tmp_path / "deleted" / "r1"
    assert lake.reports_dir() == tmp_path / "reports"
    assert lake.index_file("rahbar-v1") == tmp_path / "index" / "rahbar-v1.json"


def test_move_creates_the_destination(tmp_path: Path) -> None:
    src = tmp_path / "in" / "a.pdf"
    src.parent.mkdir()
    src.write_bytes(b"x")

    moved = Lake(tmp_path).move(src, tmp_path / "current" / "a" / "1")

    assert moved == tmp_path / "current" / "a" / "1" / "a.pdf"
    assert moved.read_bytes() == b"x" and not src.exists()


def test_lock_is_exclusive(tmp_path: Path) -> None:
    lake = Lake(tmp_path)
    with lake.lock(timeout=0.2):
        with pytest.raises(LakeLocked):
            with lake.lock(timeout=0.2):
                pass
    with lake.lock(timeout=0.2):     # released after the first block
        pass
