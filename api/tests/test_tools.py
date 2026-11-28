"""tools/trace.py (D2: rebuild the prompt for a trace id) and tools/trace_summary.py (D3)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from conftest import FakeRetriever, ScriptedProvider, good_answer, make_passage, settings_with

from app.providers.llm.prompt import RETRY_SUFFIX, build_messages
from app.services.answer import answer_question
from app.services.trace import TraceWriter, build_trace
from tools.trace import find_trace, load_traces, rebuild_messages, show
from tools.trace_summary import summarize

P1 = make_passage("academic-rules@2026-06#0010", "1.21 A student must attend at least 80% of "
                  "classes.", 0.82)


def _one_trace(tmp_path: Path) -> str:
    response = answer_question("What is the attendance requirement?", FakeRetriever([P1]),
                               ScriptedProvider(good_answer(P1)),
                               settings_with(release="release-v1", collection="rahbar-v1"),
                               tracer=TraceWriter(str(tmp_path), "api-1"))
    return response.trace_id


def test_show_rebuilds_prompt_and_hash_matches(tmp_path: Path,
                                               capsys: pytest.CaptureFixture[str]) -> None:
    trace_id = _one_trace(tmp_path)
    capsys.readouterr()

    assert show(trace_id, tmp_path) == 0

    out = capsys.readouterr().out
    assert "MATCH" in out and "MISMATCH" not in out
    assert "release-v1" in out and "rahbar-v1" in out
    assert "Question: What is the attendance requirement?" in out
    assert P1.text in out


def test_show_rebuilds_second_attempt_prompt(tmp_path: Path) -> None:
    first = build_messages("q?", [P1])
    retried = first[:1] + [{"role": "user", "content": first[1]["content"]
                            + RETRY_SUFFIX.format(error="invalid JSON")}]
    trace = build_trace(
        trace_id="t2", query="q?", rewritten_query=None, release="r", embed_model="m",
        embed_version="v", collection="c", index_generation="g", filters={}, retrieved=[],
        reranked_order=[P1.chunk_id],
        context=[{"chunk_id": P1.chunk_id, "source": P1.source, "section": P1.section,
                  "page": P1.page, "doc_id": "", "doc_version": "", "text": P1.text}],
        older_version_requested=False, prompt_version="p1", prompt=retried, model="m",
        params={"attempts": 2, "retry_error": "invalid JSON"}, response="a", citations=[],
        answered_from_context=True, abstention_reason=None, guardrail_actions=[],
        latency_ms={"total": 1.0}, cache="bypass", pod="p")
    (tmp_path / "p.jsonl").write_text(json.dumps(trace) + "\n", encoding="utf-8")

    assert rebuild_messages(find_trace(tmp_path, "t2")) == retried   # type: ignore[arg-type]
    assert show("t2", tmp_path) == 0


def test_show_reports_mismatch_when_context_edited(tmp_path: Path,
                                                   capsys: pytest.CaptureFixture[str]) -> None:
    trace_id = _one_trace(tmp_path)
    path = tmp_path / "api-1.jsonl"
    record = json.loads(path.read_text(encoding="utf-8"))
    record["context"][0]["text"] = "1.21 Attendance is optional."
    path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    capsys.readouterr()

    assert show(trace_id, tmp_path) == 1
    assert "MISMATCH" in capsys.readouterr().out


def test_show_unknown_trace_id_exits_2(tmp_path: Path) -> None:
    _one_trace(tmp_path)
    assert show("does-not-exist", tmp_path) == 2


def test_load_traces_accepts_kubectl_logs_mix(tmp_path: Path) -> None:
    lines = [
        "INFO:     Started server process [1]",
        json.dumps({"ts": "2026-11-28T10:00:00Z", "level": "INFO", "msg": "request"}),
        json.dumps({"kind": "trace", "trace_id": "abc", "ts": "2026-11-28T10:00:01Z"}),
        "{not json",
    ]
    log = tmp_path / "kubectl-logs.txt"
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")

    assert [t["trace_id"] for t in load_traces(log)] == ["abc"]


def _t(ts: str, total: float, top1: float, answered: bool, cache: str, actions: int = 0,
       release: str = "release-v1") -> dict:
    return {"kind": "trace", "trace_id": ts, "ts": ts, "release": release,
            "retrieved": [{"score": top1}, {"score": top1 - 0.1}],
            "answered_from_context": answered, "cache": cache,
            "guardrail_actions": [{"target": "passage"}] * actions,
            "latency_ms": {"retrieve": total / 10, "total": total}}


def test_summarize_one_release() -> None:
    traces = [_t("2026-11-28T10:00:00Z", 100, 0.80, True, "miss"),
              _t("2026-11-28T10:01:00Z", 200, 0.40, False, "miss", release="release-v3")]
    s = summarize(traces, None, None, release="release-v3")
    assert s["count"] == 1 and s["abstention_rate"] == 1.0
    assert s["top1_similarity"]["max"] == 0.40 and s["by_release"] == {"release-v3": 1}


def test_summarize_window_and_p95() -> None:
    traces = [
        _t("2026-11-28T09:00:00Z", 999, 0.9, True, "miss"),          # outside the window
        _t("2026-11-28T10:00:00Z", 100, 0.80, True, "miss"),
        _t("2026-11-28T10:01:00Z", 200, 0.60, False, "miss", actions=1),
        _t("2026-11-28T10:02:00Z", 300, 0.70, True, "hit"),
        _t("2026-11-28T10:03:00Z", 400, 0.50, False, "bypass"),
        _t("2026-11-28T10:04:00Z", 500, 0.40, True, "miss", release="release-v2"),
    ]
    since = datetime(2026, 11, 28, 9, 30, tzinfo=timezone.utc)

    s = summarize(traces, since, None)

    assert s["count"] == 5
    assert s["p95_ms_by_stage"]["total"] == pytest.approx(480.0)     # 400 + 0.8 * 100
    assert s["top1_similarity"]["max"] == 0.80 and s["top1_similarity"]["min"] == 0.40
    assert s["top1_similarity"]["p50"] == pytest.approx(0.60)
    assert s["abstention_rate"] == pytest.approx(0.4)
    assert s["cache_hit_rate"] == pytest.approx(0.25)              # 1 hit of 4 lookups
    assert s["injection_flagged"] == {"total": 1, "passage": 1}
    assert s["by_release"] == {"release-v1": 4, "release-v2": 1}
