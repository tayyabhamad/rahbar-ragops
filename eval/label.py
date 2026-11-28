#!/usr/bin/env python3
"""Hand labels for the faithfulness judge (Part B: "label at least 8 answers by hand and
report how often the judge agrees with you").

    python eval/label.py label eval/results/<run>.json --labeller "Your Name" --n 8
    python eval/label.py agreement eval/results/<run>.json

`label` walks the answered questions of one suite run. For each it shows the question, the
passages the model saw and the answer; you type y (every claim is supported by the
passages), n (something is not) or s (skip). Decide from the passages only. Labels are
appended to eval/human_labels.jsonl with the run's file name and a hash of the answer, so
a label always refers to the exact answer you read.

`agreement` compares your labels with the judge's verdicts on the same answers and writes
<run>-agreement.json next to the run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

LABELS = Path(__file__).resolve().parent / "human_labels.jsonl"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_labels(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def label_run(run_path: Path, labeller: str, n: int, labels_path: Path = LABELS,
              input_fn: Callable[[str], str] = input,
              print_fn: Callable[[str], None] = print) -> int:
    run = json.loads(run_path.read_text(encoding="utf-8"))
    done = {(r["run"], r["question_id"], r["labeller"]) for r in _read_labels(labels_path)}
    count = 0
    for q in run.get("per_question", []):
        if count >= n:
            break
        if not q.get("answered") or (run_path.name, q["id"], labeller) in done:
            continue
        print_fn("=" * 78)
        print_fn(f"[{q['id']}] QUESTION: {q['question']}")
        for i, c in enumerate(q.get("contexts") or [], start=1):
            if isinstance(c, dict):
                print_fn(f"--- passage {i}: {c.get('chunk_id')} (page {c.get('page')})")
                print_fn(str(c.get("text", "")))
        print_fn(f">>> ANSWER: {q.get('answer')}")
        reply = ""
        while reply not in {"y", "n", "s"}:
            reply = input_fn("Every claim supported by the passages? [y/n/s] ").strip().lower()
        if reply == "s":
            continue
        with labels_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "run": run_path.name, "question_id": q["id"],
                "answer_sha256": _sha(q.get("answer") or ""), "human_supported": reply == "y",
                "labeller": labeller,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")
        count += 1
    print_fn(f"{count} labels written to {labels_path}")
    return count


def record(run_path: Path, labeller: str, verdicts: dict[str, bool],
           labels_path: Path = LABELS) -> int:
    """Write labels the labeller gave outside this tool (e.g. read aloud or typed in a
    chat while looking at the same question, passages and answer)."""
    run = json.loads(run_path.read_text(encoding="utf-8"))
    answers = {q["id"]: q for q in run.get("per_question", [])}
    with labels_path.open("a", encoding="utf-8") as handle:
        for qid, supported in verdicts.items():
            handle.write(json.dumps({
                "run": run_path.name, "question_id": qid,
                "answer_sha256": _sha(answers[qid].get("answer") or ""),
                "human_supported": supported, "labeller": labeller,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")
    return len(verdicts)


def agreement(run_path: Path, labels_path: Path = LABELS) -> dict[str, Any]:
    run = json.loads(run_path.read_text(encoding="utf-8"))
    answers = {q["id"]: q for q in run.get("per_question", [])}
    rows = []
    for label in _read_labels(labels_path):
        q = answers.get(label["question_id"])
        if label["run"] != run_path.name or q is None:
            continue
        if label["answer_sha256"] != _sha(q.get("answer") or ""):
            continue                                   # labelled a different answer
        judge = (q.get("judge") or {}).get("supported")
        if judge is None:
            continue
        rows.append({"question_id": q["id"], "labeller": label["labeller"],
                     "human": label["human_supported"], "judge": judge})
    agree = sum(1 for r in rows if r["human"] == r["judge"])
    result = {"run": run_path.name, "n": len(rows), "agree": agree,
              "rate": agree / len(rows) if rows else None,
              "disagreements": [r for r in rows if r["human"] != r["judge"]], "labels": rows}
    out = run_path.with_name(f"{run_path.stem}-agreement.json")
    out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    lab = sub.add_parser("label")
    lab.add_argument("run", type=Path)
    lab.add_argument("--labeller", required=True)
    lab.add_argument("--n", type=int, default=8)
    agr = sub.add_parser("agreement")
    agr.add_argument("run", type=Path)
    rec = sub.add_parser("record", help="record labels given elsewhere: g01=y g02=n ...")
    rec.add_argument("run", type=Path)
    rec.add_argument("--labeller", required=True)
    rec.add_argument("verdicts", nargs="+")
    args = parser.parse_args(argv)
    if args.command == "label":
        label_run(args.run, args.labeller, args.n)
        return 0
    if args.command == "record":
        pairs = dict(v.split("=", 1) for v in args.verdicts)
        n = record(args.run, args.labeller,
                   {k: v.strip().lower() in {"y", "yes", "true", "1"} for k, v in pairs.items()})
        print(f"{n} labels recorded in {LABELS}")
        return 0
    result = agreement(args.run)
    rate = "n/a" if result["rate"] is None else f"{result['rate']:.0%}"
    print(f"{result['n']} hand labels, judge agrees on {result['agree']} ({rate})")
    for d in result["disagreements"]:
        print(f"  {d['question_id']}: you said {d['human']}, the judge said {d['judge']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
