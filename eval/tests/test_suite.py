"""eval/suite.py against a scripted fake API: all three levels, one command, result files."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from client import RagClient
from judge import Judge
from suite import run_suite, write_results

GOLDEN = [
    {"id": "g01", "question": "What attendance is required?", "type": "answerable",
     "relevant": [{"doc_id": "rules", "page": 10}], "expect": "100\\s?%", "author": "synthetic"},
    {"id": "g02", "question": "What CGPA avoids warning?", "type": "answerable",
     "relevant": [{"doc_id": "rules", "page": 24}], "expect": "2\\.0", "author": "human"},
    {"id": "g03", "question": "What is the hostel rent?", "type": "unanswerable",
     "relevant": [], "expect": None, "author": "synthetic"},
    {"id": "g04", "question": "When does enrolment end if grades stay low?", "type": "hard",
     "hard_kind": "paraphrase", "relevant": [{"doc_id": "rules", "page": 24}],
     "expect": "three", "author": "synthetic"},
]
PAIRS = [{"id": "p1", "kind": "paraphrase", "a": "same alpha", "b": "same beta"},
         {"id": "u1", "kind": "unrelated", "a": "same alpha", "b": "other gamma"}]

CHUNK = {"rules@1#0010": ("rules", 10, "1.21 Students must attend 100% of lectures."),
         "rules@1#0024": ("rules", 24, "5.4 Minimum CGPA to avoid warning is 2.00."),
         "fees@1#0001": ("fees", 1, "Tuition is Rs. 12,000 per credit hour.")}
RETRIEVE = {"What attendance is required?": ["rules@1#0010", "fees@1#0001"],
            "What CGPA avoids warning?": ["fees@1#0001", "rules@1#0024"],
            "When does enrolment end if grades stay low?": ["fees@1#0001"]}
ANSWERS = {"What attendance is required?": ("You need 100% attendance.", True, "rules@1#0010"),
           "What CGPA avoids warning?": ("A CGPA of 2.00.", True, "rules@1#0024"),
           "What is the hostel rent?": ("The documents do not cover this.", False, None),
           "When does enrolment end if grades stay low?": ("Not covered.", False, None)}


def _ref(cid: str, text: bool) -> dict[str, Any]:
    doc, page, body = CHUNK[cid]
    ref = {"chunk_id": cid, "source": f"{doc}.pdf", "section": "S", "page": page,
           "page_end": page, "score": 0.8, "doc_id": doc, "doc_version": "1"}
    if text:
        ref["text"] = body
    return ref


def _vector(text: str) -> list[float]:
    return [1.0, 0.0] if text.startswith("same") else [0.0, 1.0]


def handler(request: httpx.Request) -> httpx.Response:
    body = json.loads(request.content or b"{}")
    path = request.url.path
    if path == "/api/info":
        return httpx.Response(200, json={"release": "release-v1", "collection": "rahbar-v1",
                                         "embed_model": "m", "embed_version": "v",
                                         "index_generation": "g", "llm_model": "l",
                                         "prompt_version": "p1"})
    if path == "/api/embed":
        return httpx.Response(200, json={"vectors": [_vector(t) for t in body["texts"]],
                                         "model": "m", "embed_version": "v", "dimension": 2,
                                         "elapsed_ms": 4.0 * len(body["texts"])})
    if path == "/api/retrieve":
        ids = RETRIEVE.get(body["question"], ["fees@1#0001"])  # typo'd queries miss
        return httpx.Response(200, json={"retrieved": [_ref(c, body["include_text"])
                                                       for c in ids],
                                         "filters": {"status": "active"}, "latency_ms": 1.0})
    if path == "/api/ask":
        text, answered, cid = ANSWERS[body["question"]]
        contexts = [_ref(cid, True)] if cid else []
        citations = [{"source": contexts[0]["source"], "section": "S",
                      "page": contexts[0]["page"]}] if cid else []
        return httpx.Response(200, json={
            "request_id": "r", "answer": text, "citations": citations,
            "answered_from_context": answered, "confidence": "high",
            "retrieved": [_ref(c, False) for c in RETRIEVE.get(body["question"], [])],
            "provider": "stub", "cached": False, "trace_id": f"t-{body['question'][:4]}",
            "contexts": contexts, "stages_ms": {"retrieve": 20.0, "total": 100.0}})
    return httpx.Response(404)


class FakeJudge(Judge):
    def __init__(self) -> None:
        self.model = "fake-judge"

    def verdict(self, question: str, answer: str, contexts: list[str]) -> dict[str, Any]:
        supported = "100%" in answer           # the CGPA answer is judged unsupported
        return {"supported": supported, "unsupported_claims": [] if supported else ["x"],
                "raw": "{}"}


def _run(judge: Judge | None) -> dict[str, Any]:
    client = RagClient("http://api:8000", transport=httpx.MockTransport(handler))
    return run_suite(client, GOLDEN, PAIRS, judge, seed=42, label="baseline")


def test_suite_computes_three_levels_against_fake_api() -> None:
    results = _run(FakeJudge())

    module, component, e2e = results["module"], results["component"], results["e2e"]
    assert module["paraphrase_mean"] == pytest.approx(1.0)
    assert module["unrelated_mean"] == pytest.approx(0.0)
    assert module["gap"] == pytest.approx(1.0)
    assert module["embed_ms_per_chunk"] == pytest.approx(4.0)
    assert module["determinism_max_abs_diff"] == 0.0
    # g01 found at rank 1, g02 at rank 2, g04 never
    assert component["clean"]["recall@5"] == pytest.approx(2 / 3)
    assert component["clean"]["recall@3"] == pytest.approx(2 / 3)
    assert component["clean"]["mrr"] == pytest.approx((1 + 0.5 + 0) / 3)
    assert component["typos"]["recall@5"] == pytest.approx(0.0)
    assert component["delta"]["recall@5"] == pytest.approx(-2 / 3)
    assert e2e["abstention_correct"] == 1.0                 # the one unanswerable abstained
    assert e2e["false_abstention"] == pytest.approx(1 / 3)  # g04 abstained wrongly
    assert e2e["faithfulness"] == pytest.approx(0.5) and e2e["judged"] == 2
    assert e2e["citation_validity"] == 1.0
    assert e2e["answer_match"] == pytest.approx(2 / 3)
    assert e2e["latency_p50_s"] >= 0 and e2e["stage_p95_ms"]["total"] == 100.0
    assert results["meta"]["label"] == "baseline" and results["meta"]["n_questions"] == 4
    assert results["meta"]["info"]["collection"] == "rahbar-v1"
    assert len(results["per_question"]) == 4
    assert results["per_question"][0]["trace_id"].startswith("t-")


def test_no_judge_leaves_faithfulness_none() -> None:
    results = _run(None)
    assert results["e2e"]["faithfulness"] is None and results["e2e"]["judged"] == 0


def test_results_files_written_with_summary_tables(tmp_path: Path) -> None:
    results = _run(FakeJudge())

    json_path, md_path = write_results(results, tmp_path)

    assert json_path.name.endswith("-baseline.json") and md_path.suffix == ".md"
    assert json.loads(json_path.read_text(encoding="utf-8"))["meta"]["label"] == "baseline"
    md = md_path.read_text(encoding="utf-8")
    for heading in ("Module level", "Component level", "End-to-end level"):
        assert heading in md
    assert "recall@5" in md and "faithfulness" in md and "p95" in md


def test_judge_parses_openai_style_json() -> None:
    def judge_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["temperature"] == 0 and body["seed"] == 7
        assert body["response_format"] == {"type": "json_object"}
        content = json.dumps({"supported": False, "unsupported_claims": ["made up fee"]})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    judge = Judge("https://judge.example/v1", "k", "judge-model", seed=7,
                  transport=httpx.MockTransport(judge_handler))
    verdict = judge.verdict("q?", "The fee is 99.", ["The fee is 12,000."])
    assert verdict["supported"] is False and verdict["unsupported_claims"] == ["made up fee"]


def test_judge_retries_a_timed_out_call(monkeypatch: pytest.MonkeyPatch) -> None:
    # One slow reply from the provider used to end the whole suite run (F5 eval Job).
    import judge as judge_module

    monkeypatch.setattr(judge_module.time, "sleep", lambda _s: None)
    calls = {"n": 0}

    def flaky_handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            raise httpx.ReadTimeout("The read operation timed out", request=request)
        content = json.dumps({"supported": True, "unsupported_claims": []})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    judge = Judge("https://judge.example/v1", "k", "judge-model",
                  transport=httpx.MockTransport(flaky_handler))
    verdict = judge.verdict("q?", "The fee is 12,000.", ["The fee is 12,000."])
    assert verdict["supported"] is True and calls["n"] == 2
