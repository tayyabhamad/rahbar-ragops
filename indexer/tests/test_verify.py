"""The verification stage (A1): four checks per document, pass or fail with a reason."""

from __future__ import annotations

import json
import math
from pathlib import Path

from pipeline.lake import Registry, VersionRecord
from pipeline.meta import DocMeta
from pipeline.models import Document, Page
from pipeline.verify import (
    SeenDoc,
    check_completeness,
    check_quality,
    check_recency,
    check_uniqueness,
    doc_vector,
    verify,
    write_report,
)

POLICY = ("Students must attend every lecture and laboratory session. Up to twenty percent "
          "of absences may be condoned by the Head of Department for documented reasons. ")


def _doc(text: str, pages: int = 1, ocr: bool = False) -> Document:
    return Document(source="d.pdf", doc_version="1", superseded=False,
                    pages=[Page(source="d.pdf", page=i + 1, text=text, ocr=ocr)
                           for i in range(pages)])


def _meta(name: str = "d.pdf", doc_id: str = "rules", version: str | None = "2026",
          title: str | None = "Rules", pages: int | None = 1, date: str | None = None,
          source: str | None = "https://x", inferred: list[str] | None = None) -> DocMeta:
    return DocMeta(file=Path(name), origin_batch="b", doc_id=doc_id, title=title, source=source,
                   version=version, date=date, pages=pages, inferred=inferred or [])


def _record(sha: str = "s", text_sha: str = "t", vector: list[float] | None = None,
            status: str = "current") -> VersionRecord:
    return VersionRecord(sha256=sha, text_sha256=text_sha, status=status, title="T", source="x",
                         pages=1, origin_batch="a", file="f", doc_vector=vector,
                         verified_run="r0")


# ---------------------------------------------------------------- quality

def test_quality_fails_on_extraction_error() -> None:
    result = check_quality(None, "PdfminerException: Unexpected EOF")
    assert not result.passed and result.check == "quality"
    assert "extraction failed" in result.reason


def test_quality_fails_on_empty() -> None:
    result = check_quality(_doc("   \n  Page 1  "), None)
    assert not result.passed and "empty" in result.reason


def test_quality_fails_on_garbled() -> None:
    result = check_quality(_doc("Ã¢â‚¬ xqzt vbnm " * 50), None)
    assert not result.passed and "garbled" in result.reason


def test_quality_passes_normal_text() -> None:
    result = check_quality(_doc(POLICY * 5), None)
    assert result.passed


def test_quality_passes_ocr_pages() -> None:
    result = check_quality(_doc(POLICY * 3, pages=2, ocr=True), None)
    assert result.passed and "OCR" in result.reason


# ---------------------------------------------------------------- completeness

def test_completeness_lists_missing_fields() -> None:
    result = check_completeness(_meta(name="n.md", title=None, version=None, date=None),
                                _doc(POLICY), b"x")
    assert not result.passed
    assert "title" in result.reason and "version/date" in result.reason


def test_completeness_passes_and_names_inferred_fields() -> None:
    result = check_completeness(_meta(name="n.md", inferred=["title", "pages"]),
                                _doc(POLICY), POLICY.encode())
    assert result.passed and "inferred: title, pages" in result.reason


def test_completeness_fails_on_page_mismatch_and_missing_eof() -> None:
    result = check_completeness(_meta(pages=4), _doc(POLICY, pages=2), b"%PDF-1.4 ... cut")
    assert not result.passed
    assert "declared 4" in result.reason and "%%EOF" in result.reason


def test_completeness_passes_pdf_with_eof_and_matching_pages() -> None:
    result = check_completeness(_meta(pages=2), _doc(POLICY, pages=2), b"%PDF-1.4 ...\n%%EOF\n")
    assert result.passed


def test_completeness_fails_md_ending_mid_sentence() -> None:
    result = check_completeness(_meta(name="n.md"), _doc(POLICY + "\n\nStudents who miss the"),
                                b"x")
    assert not result.passed and "mid-sentence" in result.reason


# ---------------------------------------------------------------- recency

def test_recency_first_version_passes() -> None:
    assert check_recency(_meta(), Registry(docs={}), {}).passed


def test_recency_newer_passes_with_supersede_reason() -> None:
    registry = Registry(docs={"fee": {"2026-27": _record()}})
    result = check_recency(_meta(doc_id="fee", version="2027-28"), registry, {})
    assert result.passed and "supersedes 2026-27" in result.reason


def test_recency_older_fails_as_stale() -> None:
    registry = Registry(docs={"rules": {"2026-06": _record()}})
    result = check_recency(_meta(doc_id="rules", version="2022-08"), registry, {})
    assert not result.passed and "stale" in result.reason and "2026-06" in result.reason


def test_recency_same_version_conflict_in_batch() -> None:
    result = check_recency(_meta(doc_id="rules", version="2026"), Registry(docs={}),
                           {("rules", "2026"): "other-sha"}, sha256="this-sha")
    assert not result.passed and "conflict" in result.reason


# ---------------------------------------------------------------- uniqueness

def test_uniqueness_exact_by_raw_and_text_hash() -> None:
    registry = Registry(docs={"library": {"2026": _record(sha="RAW", text_sha="TXT")}})
    by_raw = check_uniqueness(_meta(doc_id="copy"), "RAW", "other", None, registry, [], 0.95)
    by_text = check_uniqueness(_meta(doc_id="copy"), "other", "TXT", None, registry, [], 0.95)
    in_batch = check_uniqueness(_meta(doc_id="copy2"), "B", "T2", None, Registry(docs={}),
                                [SeenDoc("first", "B", "x", None)], 0.95)
    assert not by_raw.passed and "exact duplicate of library" in by_raw.reason
    assert not by_text.passed and "exact duplicate of library" in by_text.reason
    assert not in_batch.passed and "exact duplicate of first" in in_batch.reason


def test_uniqueness_near_ignores_same_lineage() -> None:
    a = [1.0, 0.0]
    b = [0.98, math.sqrt(1 - 0.98 ** 2)]          # cosine 0.98 with a
    same = Registry(docs={"scholarship": {"2025": _record(vector=a)}})
    other = Registry(docs={"scholarship": {"2026": _record(vector=a)}})
    assert check_uniqueness(_meta(doc_id="scholarship"), "x", "y", b, same, [], 0.95).passed
    result = check_uniqueness(_meta(doc_id="scholarship-draft"), "x", "y", b, other, [], 0.95)
    assert not result.passed and "near-duplicate of scholarship" in result.reason


def test_doc_vector_is_unit_length() -> None:
    calls: list[list[str]] = []

    def fake_embed(texts: list[str]) -> list[list[float]]:
        calls.append(texts)
        return [[float(len(t)), 1.0, 2.0] for t in texts]

    vector = doc_vector(_doc(POLICY * 100), fake_embed)
    assert abs(math.sqrt(sum(v * v for v in vector)) - 1.0) < 1e-9
    assert 1 < len(calls[0]) <= 8 and all(len(t) <= 1200 for t in calls[0])


# ---------------------------------------------------------------- verdict + report

def test_verify_quarantines_on_any_fail_and_supersedes_when_newer() -> None:
    registry = Registry(docs={"fee": {"2026-27": _record(sha="old", text_sha="old")}})
    ok = verify(_meta(name="fee.md", doc_id="fee", version="2027-28"), _doc(POLICY * 3), None,
                POLICY.encode(), registry, [], {}, None, 0.95)
    bad = verify(_meta(name="x.md", title=None), _doc(POLICY * 3), None, b"y", registry, [], {},
                 None, 0.95)
    assert ok.passed and ok.action == "supersede:2026-27"
    assert [c.check for c in ok.checks] == ["quality", "completeness", "recency", "uniqueness"]
    assert not bad.passed and bad.action == "quarantine"


def test_report_md_has_one_row_per_document_and_four_check_columns(tmp_path: Path) -> None:
    registry = Registry(docs={})
    verdicts = [verify(_meta(name=f"d{i}.md", doc_id=f"d{i}"), _doc(POLICY * 3), None,
                       f"raw{i}".encode(), registry, [], {}, None, 0.95) for i in range(3)]

    json_path, md_path = write_report(verdicts, "run-7", tmp_path)

    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["run_id"] == "run-7" and len(data["documents"]) == 3
    assert set(data["documents"][0]["checks"]) == {"quality", "completeness", "recency",
                                                   "uniqueness"}
    rows = [ln for ln in md_path.read_text(encoding="utf-8").splitlines()
            if ln.startswith("| d")]
    assert len(rows) == 3
    header = next(ln for ln in md_path.read_text(encoding="utf-8").splitlines()
                  if ln.startswith("| File"))
    for column in ("quality", "completeness", "recency", "uniqueness"):
        assert column in header
