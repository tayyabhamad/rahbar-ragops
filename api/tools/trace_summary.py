"""Summarise the trace log over a time window (D3).

    python -m tools.trace_summary --dir /traces --last 2h
    python -m tools.trace_summary --dir traces/ --since 2026-11-28T10:00:00Z --out summary.json

Reports what the paper's monitorability quality asks to watch: the top-1 retrieval
similarity distribution, the abstention rate, the cache hit rate (hits over lookups;
bypassed requests are not lookups), the p95 latency per stage, and the number of injection
attempts the rails flagged, plus the request count per release.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from tools.trace import DEFAULT_DIR, load_traces

_DURATION = re.compile(r"^(\d+)([smhd])$")


def percentile(values: list[float], p: float) -> float:
    """Linear interpolation between closest ranks (p in 0..100)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * p / 100
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def _ts(trace: dict[str, Any]) -> datetime | None:
    try:
        return datetime.strptime(str(trace.get("ts")), "%Y-%m-%dT%H:%M:%SZ").replace(
            tzinfo=timezone.utc)
    except ValueError:
        return None


def summarize(traces: Iterable[dict[str, Any]], since: datetime | None,
              until: datetime | None, release: str | None = None) -> dict[str, Any]:
    window = []
    for t in traces:
        ts = _ts(t)
        if ts is None or (since and ts < since) or (until and ts > until):
            continue
        if release and t.get("release") != release:
            continue
        window.append(t)
    top1 = [max(r["score"] for r in t["retrieved"]) for t in window if t.get("retrieved")]
    bins: Counter[str] = Counter()
    for score in top1:
        low = min(int(score * 20), 19) / 20
        bins[f"{low:.2f}-{low + 0.05:.2f}"] += 1
    stages: dict[str, list[float]] = {}
    for t in window:
        for stage, ms in (t.get("latency_ms") or {}).items():
            stages.setdefault(stage, []).append(float(ms))
    hits = sum(1 for t in window if t.get("cache") == "hit")
    lookups = sum(1 for t in window if t.get("cache") in ("hit", "miss"))
    flagged: Counter[str] = Counter()
    for t in window:
        for action in t.get("guardrail_actions") or []:
            flagged[str(action.get("target", "unknown"))] += 1
    times = [ts for ts in (_ts(t) for t in window) if ts]
    return {
        "count": len(window),
        "window": {"since": since.isoformat() if since else None,
                   "until": until.isoformat() if until else None,
                   "first": min(times).isoformat() if times else None,
                   "last": max(times).isoformat() if times else None},
        "top1_similarity": {
            "n": len(top1),
            "min": min(top1) if top1 else None,
            "p25": percentile(top1, 25) if top1 else None,
            "p50": percentile(top1, 50) if top1 else None,
            "p75": percentile(top1, 75) if top1 else None,
            "max": max(top1) if top1 else None,
            "histogram": dict(sorted(bins.items())),
        },
        "abstention_rate": (sum(1 for t in window if not t.get("answered_from_context"))
                            / len(window)) if window else None,
        "cache_hit_rate": hits / lookups if lookups else None,
        "cache": {"hit": hits, "lookups": lookups,
                  "bypass": sum(1 for t in window if t.get("cache") == "bypass")},
        "p95_ms_by_stage": {s: round(percentile(v, 95), 2) for s, v in sorted(stages.items())},
        "injection_flagged": {"total": sum(flagged.values()), **dict(sorted(flagged.items()))},
        "by_release": dict(sorted(Counter(str(t.get("release")) for t in window).items())),
    }


def _parse_time(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _parse_last(text: str) -> timedelta:
    found = _DURATION.match(text)
    if not found:
        raise argparse.ArgumentTypeError("use e.g. 30m, 2h or 1d")
    n, unit = int(found.group(1)), found.group(2)
    return timedelta(**{{"s": "seconds", "m": "minutes", "h": "hours", "d": "days"}[unit]: n})


def _print(summary: dict[str, Any]) -> None:
    t1 = summary["top1_similarity"]
    rows = [
        ("traces in window", summary["count"]),
        ("window", f"{summary['window']['first']} .. {summary['window']['last']}"),
        ("top-1 similarity min/p25/p50/p75/max",
         " / ".join("-" if t1[k] is None else f"{t1[k]:.3f}"
                    for k in ("min", "p25", "p50", "p75", "max"))),
        ("abstention rate", "-" if summary["abstention_rate"] is None
         else f"{summary['abstention_rate']:.1%}"),
        ("cache hit rate", "-" if summary["cache_hit_rate"] is None
         else f"{summary['cache_hit_rate']:.1%} ({summary['cache']['hit']}/"
              f"{summary['cache']['lookups']} lookups, {summary['cache']['bypass']} bypass)"),
        ("injection attempts flagged", json.dumps(summary["injection_flagged"])),
        ("requests by release", json.dumps(summary["by_release"])),
    ]
    width = max(len(r[0]) for r in rows)
    for name, value in rows:
        print(f"{name:<{width}}  {value}")
    print("p95 latency by stage (ms):")
    for stage, ms in summary["p95_ms_by_stage"].items():
        print(f"  {stage:<10} {ms:>10.1f}")
    print("top-1 similarity histogram:")
    for bucket, n in t1["histogram"].items():
        print(f"  {bucket}  {'#' * n} {n}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarise trace records over a window.")
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--since", type=_parse_time)
    parser.add_argument("--until", type=_parse_time)
    parser.add_argument("--last", type=_parse_last, help="e.g. 2h: since now minus 2 hours")
    parser.add_argument("--release", help="only the traces of this release (e.g. release-v3)")
    parser.add_argument("--out", type=Path, help="also write the summary as JSON")
    args = parser.parse_args(argv)
    since = args.since or (datetime.now(timezone.utc) - args.last if args.last else None)
    summary = summarize(load_traces(args.dir), since, args.until, args.release)
    _print(summary)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(f"written: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
