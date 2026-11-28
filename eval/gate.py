#!/usr/bin/env python3
"""The release gate (C2): does a candidate's suite result clear the thresholds?

    python eval/gate.py --baseline baseline.json --candidate C.json --thresholds gate.yaml
    python eval/gate.py --baseline /results/baseline.json --candidate latest:candidate \
        --results-dir /results --thresholds /config/gate.yaml --out /results/gates

Rules (thresholds come from a file: the ConfigMap `gate-thresholds` on the cluster, so a
threshold changes without rebuilding any image):

| Rule               | Passes when                                                  |
| ------------------ | ------------------------------------------------------------ |
| recall@5           | candidate >= baseline - max_recall5_drop                     |
| faithfulness       | candidate >= min_faithfulness (and it was measured at all)   |
| latency_p95_s      | candidate <= max_p95_latency_s                               |
| abstention_correct | candidate >= baseline - max_abstention_drop                  |

Prints one row per rule and `GATE: PASS` or `GATE: FAIL`; exits 0 or 1, which is what
makes the eval Job succeed or fail.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml  # type: ignore[import-untyped]


@dataclass
class RuleResult:
    rule: str
    baseline: float | None
    candidate: float | None
    limit: str
    passed: bool


def _get(run: dict[str, Any], *path: str) -> float | None:
    node: Any = run
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return None
        node = node[key]
    return float(node) if isinstance(node, (int, float)) else None


def apply_gate(baseline: dict[str, Any], candidate: dict[str, Any],
               t: dict[str, Any]) -> list[RuleResult]:
    out = []
    b, c = _get(baseline, "component", "clean", "recall@5"), \
        _get(candidate, "component", "clean", "recall@5")
    drop = float(t["max_recall5_drop"])
    floor = (b - drop) if b is not None else None
    out.append(RuleResult("recall@5", b, c, f">= baseline - {drop}"
                          + (f" = {floor:.4f}" if floor is not None else ""),
                          c is not None and floor is not None and c >= floor - 1e-12))
    c = _get(candidate, "e2e", "faithfulness")
    minimum = float(t["min_faithfulness"])
    out.append(RuleResult("faithfulness", _get(baseline, "e2e", "faithfulness"), c,
                          f">= {minimum}", c is not None and c >= minimum))
    c = _get(candidate, "e2e", "latency_p95_s")
    ceiling = float(t["max_p95_latency_s"])
    out.append(RuleResult("latency_p95_s", _get(baseline, "e2e", "latency_p95_s"), c,
                          f"<= {ceiling}", c is not None and c <= ceiling))
    b, c = _get(baseline, "e2e", "abstention_correct"), _get(candidate, "e2e", "abstention_correct")
    drop = float(t.get("max_abstention_drop", 0.0))
    floor = (b - drop) if b is not None else None
    out.append(RuleResult("abstention_correct", b, c, f">= baseline - {drop}",
                          c is not None and floor is not None and c >= floor - 1e-12))
    return out


def latest(results_dir: Path, label: str) -> Path:
    found = sorted(results_dir.glob(f"*-{label}.json"))
    if not found:
        raise SystemExit(f"no *-{label}.json in {results_dir}")
    return found[-1]


def _fmt(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.4f}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Apply the release gate.")
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--candidate", required=True, help="a result file or latest:<label>")
    parser.add_argument("--thresholds", type=Path, required=True)
    parser.add_argument("--results-dir", type=Path, default=Path("eval/results"))
    parser.add_argument("--out", type=Path, help="also write gate-<ts>.json here")
    args = parser.parse_args(argv)

    candidate_path = latest(args.results_dir, args.candidate.split(":", 1)[1]) \
        if args.candidate.startswith("latest:") else Path(args.candidate)
    thresholds = yaml.safe_load(args.thresholds.read_text(encoding="utf-8"))
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    candidate = json.loads(candidate_path.read_text(encoding="utf-8"))
    rules = apply_gate(baseline, candidate, thresholds)
    passed = all(r.passed for r in rules)

    info = (candidate.get("meta") or {}).get("info") or {}
    print(f"release gate: candidate {candidate_path.name} "
          f"(release {info.get('release')}, collection {info.get('collection')})")
    print(f"              baseline  {args.baseline.name}; thresholds {args.thresholds}")
    print(f"{'rule':<20} {'baseline':>10} {'candidate':>10}  {'limit':<34} result")
    for r in rules:
        print(f"{r.rule:<20} {_fmt(r.baseline):>10} {_fmt(r.candidate):>10}  {r.limit:<34} "
              f"{'pass' if r.passed else 'FAIL'}")
    print(f"GATE: {'PASS' if passed else 'FAIL'}")
    if args.out:
        args.out.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
        record = {"ts": stamp, "passed": passed, "candidate": candidate_path.name,
                  "baseline": args.baseline.name, "thresholds": thresholds,
                  "rules": [asdict(r) for r in rules], "candidate_info": info}
        path = args.out / f"gate-{stamp}-{candidate_path.stem}.json"
        n = 1
        while path.exists():
            n += 1
            path = args.out / f"gate-{stamp}-{candidate_path.stem}-{n}.json"
        path.write_text(json.dumps(record, indent=2), encoding="utf-8")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
