#!/usr/bin/env python3
"""Compare two suite results metric by metric (stochasticity, baseline vs candidate, E3).

    python eval/compare.py eval/results/A.json eval/results/B.json --out eval/results/x.md

Every numeric metric of the module, component and end-to-end levels is listed with both
values and the difference (B minus A). Per-pair and per-question details are left out.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SECTIONS = ("module", "component", "e2e")
SKIP = {"pairs", "n_pairs"}


def _flatten(node: Any, prefix: str, out: dict[str, float]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if key not in SKIP:
                _flatten(value, f"{prefix}.{key}", out)
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        out[prefix] = float(node)


def flatten(run: dict[str, Any]) -> dict[str, float]:
    out: dict[str, float] = {}
    for section in SECTIONS:
        _flatten(run.get(section) or {}, section, out)
    return out


def diff(a: dict[str, Any], b: dict[str, Any]
         ) -> list[tuple[str, float | None, float | None, float | None]]:
    fa, fb = flatten(a), flatten(b)
    rows = []
    for metric in sorted(set(fa) | set(fb), key=lambda m: (SECTIONS.index(m.split(".")[0]), m)):
        va, vb = fa.get(metric), fb.get(metric)
        rows.append((metric, va, vb, (vb - va) if va is not None and vb is not None else None))
    return rows


def _fmt(v: float | None) -> str:
    return "n/a" if v is None else f"{v:.4f}"


def markdown(a_name: str, b_name: str, rows: list[tuple[str, float | None, float | None,
                                                          float | None]]) -> str:
    lines = [f"| Metric | {a_name} | {b_name} | Difference |", "| --- | --- | --- | --- |"]
    lines += [f"| {m} | {_fmt(va)} | {_fmt(vb)} | {_fmt(d)} |" for m, va, vb, d in rows]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare two suite result files.")
    parser.add_argument("a", type=Path)
    parser.add_argument("b", type=Path)
    parser.add_argument("--names", nargs=2, metavar=("A", "B"))
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    a = json.loads(args.a.read_text(encoding="utf-8"))
    b = json.loads(args.b.read_text(encoding="utf-8"))
    names = args.names or [args.a.stem, args.b.stem]
    text = (f"# {names[0]} vs {names[1]}\n\nA = `{args.a.name}`, B = `{args.b.name}`; "
            "difference = B - A.\n\n" + markdown(names[0], names[1], diff(a, b)))
    print(text)
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
