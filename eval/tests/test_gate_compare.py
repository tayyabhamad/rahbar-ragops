"""Release gate (C2), run comparison (stochasticity, C1, E3) and hand-label agreement."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from compare import diff
from gate import apply_gate, latest, main as gate_main
from label import agreement, label_run

THRESHOLDS = {"max_recall5_drop": 0.02, "min_faithfulness": 0.80, "max_p95_latency_s": 20.0,
              "max_abstention_drop": 0.0}


def _run(recall5: float = 0.80, faith: float | None = 0.90, p95: float = 8.0,
         abstain: float = 1.0, label: str = "x") -> dict:
    return {"meta": {"label": label},
            "module": {"gap": 0.4, "paraphrase_mean": 0.8, "pairs": [{"id": "p1"}]},
            "component": {"clean": {"recall@5": recall5, "mrr": 0.7},
                          "typos": {"recall@5": recall5 - 0.1}, "delta": {"recall@5": -0.1}},
            "e2e": {"faithfulness": faith, "latency_p95_s": p95, "abstention_correct": abstain,
                    "stage_p95_ms": {"total": 900.0}},
            "per_question": []}


def test_gate_fails_on_recall_drop_over_two_points() -> None:
    rules = apply_gate(_run(0.80), _run(0.77), THRESHOLDS)
    recall = next(r for r in rules if r.rule == "recall@5")
    assert recall.passed is False and recall.baseline == 0.80 and recall.candidate == 0.77
    assert not all(r.passed for r in rules)


def test_gate_passes_within_thresholds() -> None:
    rules = apply_gate(_run(0.80), _run(0.79, faith=0.85, p95=12.0, abstain=1.0), THRESHOLDS)
    assert all(r.passed for r in rules)
    assert {r.rule for r in rules} == {"recall@5", "faithfulness", "latency_p95_s",
                                       "abstention_correct"}


def test_gate_fails_when_faithfulness_was_not_measured() -> None:
    rules = apply_gate(_run(), _run(faith=None), THRESHOLDS)
    assert next(r for r in rules if r.rule == "faithfulness").passed is False


def test_gate_threshold_change_flips_outcome() -> None:
    baseline, candidate = _run(0.80), _run(0.70)
    strict = apply_gate(baseline, candidate, THRESHOLDS)
    loose = apply_gate(baseline, candidate, {**THRESHOLDS, "max_recall5_drop": 0.15})
    assert not all(r.passed for r in strict) and all(r.passed for r in loose)


def test_gate_cli_exit_codes_and_latest(tmp_path: Path) -> None:
    (tmp_path / "20261201T100000Z-candidate.json").write_text(json.dumps(_run(0.50)),
                                                               encoding="utf-8")
    (tmp_path / "20261201T110000Z-candidate.json").write_text(json.dumps(_run(0.79)),
                                                               encoding="utf-8")
    (tmp_path / "baseline.json").write_text(json.dumps(_run(0.80)), encoding="utf-8")
    thresholds = tmp_path / "gate.yaml"
    thresholds.write_text("max_recall5_drop: 0.02\nmin_faithfulness: 0.8\n"
                          "max_p95_latency_s: 20\nmax_abstention_drop: 0.0\n", encoding="utf-8")

    assert latest(tmp_path, "candidate").name == "20261201T110000Z-candidate.json"
    args = ["--baseline", str(tmp_path / "baseline.json"), "--thresholds", str(thresholds),
            "--results-dir", str(tmp_path), "--out", str(tmp_path / "gates")]
    assert gate_main(args + ["--candidate", "latest:candidate"]) == 0
    assert gate_main(args + ["--candidate", str(tmp_path / "20261201T100000Z-candidate.json")]) == 1
    assert len(list((tmp_path / "gates").glob("gate-*.json"))) == 2


def test_compare_reports_deltas() -> None:
    rows = {m: (a, b, d) for m, a, b, d in diff(_run(0.80), _run(0.70, p95=10.0))}
    assert rows["component.clean.recall@5"][2] == -0.10000000000000009 or \
        abs(rows["component.clean.recall@5"][2] + 0.10) < 1e-9
    assert rows["e2e.latency_p95_s"] == (8.0, 10.0, 2.0)
    assert rows["e2e.stage_p95_ms.total"] == (900.0, 900.0, 0.0)
    assert not any(m.startswith("module.pairs") for m in rows)


def _labelled_run(tmp_path: Path) -> Path:
    run = {"meta": {"label": "baseline", "ts": "T"}, "per_question": [
        {"id": "g01", "question": "q1", "answer": "a1", "answered": True,
         "contexts": [{"chunk_id": "c1", "source": "s", "page": 1, "text": "t1"}],
         "judge": {"supported": True}},
        {"id": "g02", "question": "q2", "answer": "a2", "answered": True,
         "contexts": [{"chunk_id": "c2", "source": "s", "page": 2, "text": "t2"}],
         "judge": {"supported": False}},
        {"id": "g03", "question": "q3", "answer": "a3", "answered": False}]}
    path = tmp_path / "T-baseline.json"
    path.write_text(json.dumps(run), encoding="utf-8")
    return path


def test_label_run_records_human_verdicts_and_skips_unanswered(tmp_path: Path) -> None:
    run = _labelled_run(tmp_path)
    labels = tmp_path / "human_labels.jsonl"
    replies = iter(["y", "y"])
    shown: list[str] = []

    n = label_run(run, "Tayyab", 8, labels, input_fn=lambda _: next(replies),
                  print_fn=shown.append)

    rows = [json.loads(x) for x in labels.read_text(encoding="utf-8").splitlines()]
    assert n == 2 and [r["question_id"] for r in rows] == ["g01", "g02"]
    assert rows[0]["answer_sha256"] == hashlib.sha256(b"a1").hexdigest()
    assert rows[0]["labeller"] == "Tayyab" and rows[0]["run"] == "T-baseline.json"
    assert any("t1" in s for s in shown)          # the passages are shown to the labeller


def test_record_writes_given_verdicts(tmp_path: Path) -> None:
    from label import record

    run = _labelled_run(tmp_path)
    labels = tmp_path / "human_labels.jsonl"

    n = record(run, "Tayyab", {"g01": True, "g02": True}, labels)

    rows = [json.loads(x) for x in labels.read_text(encoding="utf-8").splitlines()]
    assert n == 2 and {r["question_id"]: r["human_supported"] for r in rows} == \
        {"g01": True, "g02": True}
    assert agreement(run, labels)["rate"] == 0.5


def test_agreement_rate(tmp_path: Path) -> None:
    run = _labelled_run(tmp_path)
    labels = tmp_path / "human_labels.jsonl"
    replies = iter(["y", "y"])
    label_run(run, "Tayyab", 8, labels, input_fn=lambda _: next(replies), print_fn=lambda _: None)

    result = agreement(run, labels)

    assert result["n"] == 2 and result["agree"] == 1 and result["rate"] == 0.5
    assert result["disagreements"][0]["question_id"] == "g02"
    assert (tmp_path / "T-baseline-agreement.json").exists()
