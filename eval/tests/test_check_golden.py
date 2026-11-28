"""eval/check_golden.py: the golden set meets the assignment's counts (Part B)."""

from __future__ import annotations

from check_golden import check, known_doc_ids


def _q(i: int, type_: str = "answerable", author: str = "synthetic",
       reviewed_by: str | None = "Tayyab", doc: str = "academic-rules") -> dict:
    relevant = [] if type_ == "unanswerable" else [{"doc_id": doc, "page": 3}]
    return {"id": f"g{i:02d}", "question": f"Question number {i}?", "type": type_,
            "hard_kind": "paraphrase" if type_ == "hard" else None, "relevant": relevant,
            "expect": None, "author": author, "reviewed_by": reviewed_by, "batch": "a",
            "added_in": "base"}


def _valid() -> list[dict]:
    qs = [_q(i) for i in range(1, 16)]                                      # 15 answerable
    qs += [_q(i, "unanswerable") for i in range(16, 21)]                    # 5 unanswerable
    qs += [_q(i, "hard") for i in range(21, 26)]                            # 5 hard
    for q in qs[:8]:
        q["author"], q["reviewed_by"] = "human", None                       # 8 human-written
    return qs


DOCS = {"academic-rules", "fee-structure"}


def test_check_passes_minimal_valid_set() -> None:
    assert check(_valid(), DOCS) == []


def test_check_reports_each_shortfall() -> None:
    qs = _valid()[:20]                       # drops the 5 hard ones
    for q in qs:
        q["author"], q["reviewed_by"] = "synthetic", None
    qs[0]["relevant"] = [{"doc_id": "no-such-doc", "page": 1}]
    qs[1]["id"] = qs[2]["id"]
    qs[3]["relevant"] = [{"doc_id": "academic-rules"}]                       # page missing

    problems = check(qs, DOCS)

    joined = "\n".join(problems)
    assert "25 questions" in joined
    assert "hard" in joined
    assert "human" in joined
    assert "reviewed" in joined
    assert "no-such-doc" in joined
    assert "duplicate id" in joined
    assert "page" in joined


def test_unanswerable_must_have_no_relevant_documents() -> None:
    qs = _valid()
    qs[16]["relevant"] = [{"doc_id": "academic-rules", "page": 2}]
    assert any("unanswerable" in p for p in check(qs, DOCS))


def test_known_doc_ids_cover_batch_a_and_batch_b() -> None:
    docs = known_doc_ids()
    assert {"academic-rules", "fee-structure", "grading-page", "student-handbook"} <= docs
    assert {"library-rules", "scholarship-renewal", "conduct-addendum"} <= docs
