"""Query coverage (E2, E4): how much real usage the golden set covers."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from query_coverage import coverage, group_topics, main as coverage_main, threshold_from

TOPICS = {"attendance": [1, 0, 0, 0], "fee": [0, 1, 0, 0], "bus": [0, 0, 1, 0],
          "cafeteria": [0, 0, 0, 1]}


def fake_embed(texts: list[str]) -> list[list[float]]:
    out = []
    for t in texts:
        vec = [0.0, 0.0, 0.0, 0.0]
        for word, axis in TOPICS.items():
            if word in t.lower():
                vec = [a + b for a, b in zip(vec, axis)]
        out.append(vec if any(vec) else [0.1, 0.1, 0.1, 0.1])
    return out


GOLDEN = [{"id": "g1", "question": "What attendance is required?"},
          {"id": "g2", "question": "What is the fee per credit hour?"}]
LIVE = [{"id": "l1", "query": "attendance needed for exams"},
        {"id": "l2", "query": "fee for BS"},
        {"id": "l3", "query": "bus timings to campus"},
        {"id": "l4", "query": "bus route for G-11"},
        {"id": "l5", "query": "cafeteria menu"}]


def test_coverage_share_and_uncovered_topics() -> None:
    result = coverage(LIVE, GOLDEN, fake_embed, threshold=0.8)

    assert result["n"] == 5 and result["share_covered"] == pytest.approx(0.4)
    covered = {q["id"]: q["covered"] for q in result["per_query"]}
    assert covered == {"l1": True, "l2": True, "l3": False, "l4": False, "l5": False}
    assert result["per_query"][0]["best_golden_id"] == "g1"
    topics = sorted(sorted(t["queries"]) for t in result["uncovered_topics"])
    assert topics == [["bus route for G-11", "bus timings to campus"], ["cafeteria menu"]]
    bus = next(t for t in result["uncovered_topics"] if len(t["queries"]) == 2)
    assert "bus" in bus["keywords"]


def test_group_topics_clusters_similar_queries() -> None:
    queries = ["bus timings", "bus route", "cafeteria menu"]
    groups = group_topics(queries, fake_embed(queries), link=0.6)
    assert sorted(len(g["queries"]) for g in groups) == [1, 2]


def test_threshold_from_midpoint() -> None:
    results = {"module": {"paraphrase_mean": 0.81, "unrelated_mean": 0.32}}
    assert threshold_from(results) == pytest.approx(0.565)    # (0.81 + 0.32) / 2


def test_cli_exit_code_and_files(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["texts"]
        return httpx.Response(200, json={"vectors": fake_embed(texts), "model": "m",
                                         "embed_version": "v", "dimension": 4,
                                         "elapsed_ms": 1.0})

    live, golden = tmp_path / "live.jsonl", tmp_path / "golden.jsonl"
    live.write_text("\n".join(json.dumps(q) for q in LIVE), encoding="utf-8")
    golden.write_text("\n".join(json.dumps(q) for q in GOLDEN), encoding="utf-8")
    args = ["--api", "http://api:8000", "--live", str(live), "--golden", str(golden),
            "--threshold", "0.8", "--out", str(tmp_path / "out")]

    transport = httpx.MockTransport(handler)
    assert coverage_main(args + ["--target", "0.85"], transport=transport) == 1
    assert coverage_main(args + ["--target", "0.40"], transport=transport) == 0
    assert len(list((tmp_path / "out").glob("*-coverage.md"))) >= 1
