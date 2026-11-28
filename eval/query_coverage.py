#!/usr/bin/env python3
"""Query coverage (RAGOps 4.2.7, Part E): do the tests still match real usage?

    python eval/query_coverage.py --api http://localhost:8000 --threshold-from eval/results/<baseline>.json
    python eval/query_coverage.py --api http://localhost:8000 --threshold 0.62 --target 0.85

For every live query (eval/live_queries.jsonl) find the most similar golden question by
cosine similarity of their embeddings, using the release's own embedder (/api/embed). A
live query is *covered* when that best score reaches the threshold. The share covered is
compared with a target (85 %, the paper's example); below it, the script exits 1.

Threshold. Taken from the module-level measurement of the same embedder: the midpoint
between the mean cosine of paraphrase pairs and of unrelated pairs. A live query that is
as close to a golden question as a paraphrase usually is counts as covered; one only as
close as unrelated text does not.

The uncovered queries are grouped into topics by single-link clustering (two queries join
a topic when their cosine is at least `link`), each topic named by its most frequent words.
Those topics are what the golden set should grow into (E4).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from client import RagClient
from metrics import cosine

HERE = Path(__file__).resolve().parent
EmbedFn = Callable[[list[str]], list[list[float]]]
_STOP = set("a an the and or of to in on for with by at from as is are was were be been do does "
            "did i me my we our you your it its this that what which who how when where why can "
            "will would should could there their them they he she his her if not no any all "
            "much many get got have has had".split())


def threshold_from(results: dict[str, Any]) -> float:
    module = results["module"]
    return round((float(module["paraphrase_mean"]) + float(module["unrelated_mean"])) / 2, 3)


def _keywords(queries: list[str], n: int = 3) -> list[str]:
    counts: Counter[str] = Counter()
    for q in queries:
        for word in dict.fromkeys(re.findall(r"[a-z][a-z0-9\-]+", q.lower())):
            if word not in _STOP:
                counts[word] += 1
    return [w for w, _ in counts.most_common(n)]


def group_topics(queries: list[str], vectors: list[list[float]],
                 link: float = 0.6) -> list[dict[str, Any]]:
    parent = list(range(len(queries)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(queries)):
        for j in range(i + 1, len(queries)):
            if cosine(vectors[i], vectors[j]) >= link:
                parent[find(i)] = find(j)
    groups: dict[int, list[str]] = {}
    for i, q in enumerate(queries):
        groups.setdefault(find(i), []).append(q)
    topics = [{"keywords": _keywords(qs), "queries": qs} for qs in groups.values()]
    return sorted(topics, key=lambda t: -len(t["queries"]))


def coverage(live: list[dict], golden: list[dict], embed: EmbedFn, threshold: float,
             link: float = 0.6) -> dict[str, Any]:
    live_vecs = embed([q["query"] for q in live])
    gold_vecs = embed([q["question"] for q in golden])
    per_query = []
    for q, v in zip(live, live_vecs):
        scores = [cosine(v, g) for g in gold_vecs]
        best = max(range(len(scores)), key=scores.__getitem__)
        per_query.append({"id": q["id"], "query": q["query"], "domain": q.get("domain"),
                          "best_golden_id": golden[best]["id"],
                          "best_golden_question": golden[best]["question"],
                          "score": round(scores[best], 4),
                          "covered": scores[best] >= threshold})
    uncovered = [(p["query"], v) for p, v in zip(per_query, live_vecs) if not p["covered"]]
    topics = group_topics([u[0] for u in uncovered], [u[1] for u in uncovered], link) \
        if uncovered else []
    return {"threshold": threshold, "link": link, "n": len(live),
            "share_covered": sum(p["covered"] for p in per_query) / len(live) if live else 0.0,
            "n_golden": len(golden), "per_query": per_query, "uncovered_topics": topics}


def _markdown(r: dict[str, Any], target: float) -> str:
    lines = [f"# Query coverage ({r['ts']})", "",
             f"{r['n']} live queries against {r['n_golden']} golden questions; threshold "
             f"{r['threshold']} ({r['threshold_source']}); target {target:.0%}.", "",
             f"**Covered: {r['share_covered']:.1%}** "
             f"({'meets' if r['share_covered'] >= target else 'BELOW'} the target).", "",
             "## Uncovered topics", "", "| Topic (keywords) | Queries |", "| --- | --- |"]
    for t in r["uncovered_topics"]:
        lines.append(f"| {', '.join(t['keywords'])} | {'; '.join(t['queries'])} |")
    lines += ["", "## Every live query", "", "| id | domain | score | covered | nearest golden |",
              "| --- | --- | --- | --- | --- |"]
    for p in r["per_query"]:
        lines.append(f"| {p['id']} | {p.get('domain')} | {p['score']:.3f} | {p['covered']} | "
                     f"{p['best_golden_id']}: {p['best_golden_question']} |")
    return "\n".join(lines) + "\n"


def _load(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def main(argv: list[str] | None = None, transport: httpx.BaseTransport | None = None) -> int:
    parser = argparse.ArgumentParser(description="Live-query coverage of the golden set.")
    parser.add_argument("--api", required=True)
    parser.add_argument("--live", type=Path, default=HERE / "live_queries.jsonl")
    parser.add_argument("--golden", type=Path, default=HERE / "golden.jsonl")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--threshold", type=float)
    group.add_argument("--threshold-from", type=Path, help="a suite result (module level)")
    parser.add_argument("--target", type=float, default=0.85)
    parser.add_argument("--link", type=float, default=0.6)
    parser.add_argument("--label", default="coverage")
    parser.add_argument("--out", type=Path, default=HERE / "results")
    args = parser.parse_args(argv)

    client = RagClient(args.api, transport=transport)

    def embed(texts: list[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), 16):
            vectors.extend(client.embed(texts[start:start + 16])["vectors"])
        return vectors

    if args.threshold is not None:
        threshold, source = args.threshold, "given"
    else:
        threshold = threshold_from(json.loads(args.threshold_from.read_text(encoding="utf-8")))
        source = f"midpoint of paraphrase and unrelated means in {args.threshold_from.name}"
    result = coverage(_load(args.live), _load(args.golden), embed, threshold, args.link)
    result.update({"ts": time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()),
                   "threshold_source": source, "target": args.target})
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"{result['ts']}-{args.label}"
    (args.out / f"{stem}.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    text = _markdown(result, args.target)
    (args.out / f"{stem}.md").write_text(text, encoding="utf-8")
    print(text)
    ok = result["share_covered"] >= args.target
    print(f"COVERAGE: {result['share_covered']:.1%} {'>=' if ok else '<'} target "
          f"{args.target:.0%} -> exit {0 if ok else 1}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
