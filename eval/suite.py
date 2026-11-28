#!/usr/bin/env python3
"""The offline test suite at three levels (RAGOps 4.2.5, Table 1), in one command.

    python eval/suite.py --api http://localhost:8000 --label baseline
    python eval/suite.py --api http://api-candidate:8000 --label candidate --out /results

Levels, all against the release behind --api (its /api/info is recorded in the result):

* module (embedding): mean cosine of the paraphrase pairs and of the unrelated pairs in
  eval/embedding_pairs.jsonl and the gap between them; embedding time per chunk (server
  side, over the chunks the component level retrieved); determinism (the same texts
  embedded twice, largest absolute difference).
* component (retrieval): recall@3, recall@5, MRR and nDCG@5 over the questions with
  ground truth (eval/metrics.py), then the noise test: every query gets seeded typos and
  each metric is reported again with its delta.
* end-to-end (answers, cache bypassed): faithfulness (LLM judge on every answered
  question), abstention correctness on the unanswerable questions, false abstentions on
  the answerable and hard ones, citation validity (each citation names a passage the
  response retrieved), answer match (the golden `expect` regex), latency p50 and p95, and
  p95 per pipeline stage.

The result is eval/results/<UTC timestamp>-<label>.json plus a .md with one summary table
per level. Seeds are fixed (typos, the generator's LLM_SEED, the judge's seed); comparing
two runs (eval/compare.py) shows what variation remains.

The golden set must pass eval/check_golden.py first (the measured runs need the group's
hand work); --allow-incomplete-golden marks a smoke run, whose numbers are never reported.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import sys
import time
from pathlib import Path
from typing import Any

from client import RagClient
from judge import Judge
from metrics import cosine, mean, mrr, ndcg_at_k, percentile, recall_at_k, typo

HERE = Path(__file__).resolve().parent
EMBED_BATCH = 16
MAX_TIMED_CHUNKS = 48
TYPO_RATE = 0.3


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("//")]


def noisy(question: str, rng: random.Random) -> str:
    """Seeded typos; a query the dice left untouched gets one typo in its longest word, so
    every query in the noise test is actually noisy."""
    out = typo(question, rng, TYPO_RATE)
    if out != question:
        return out
    words = question.split(" ")
    i = max(range(len(words)), key=lambda j: len(words[j]))
    w = words[i]
    if len(w) >= 4:
        words[i] = w[0] + w[2] + w[1] + w[3:]
    return " ".join(words)


# ------------------------------------------------------------------------------ levels

def component_level(client: RagClient, golden: list[dict], seed: int,
                    chunk_texts: dict[str, str]) -> tuple[dict[str, Any], dict[str, dict]]:
    rng = random.Random(seed)
    per: dict[str, dict] = {}
    scores: dict[str, dict[str, list[float | None]]] = {"clean": {}, "typos": {}}
    for q in golden:
        if not q.get("relevant"):
            continue
        for variant in ("clean", "typos"):
            text = q["question"] if variant == "clean" else noisy(q["question"], rng)
            hits = client.retrieve(text, k=5, include_text=True)["retrieved"]
            if variant == "clean":
                for h in hits:
                    chunk_texts.setdefault(h["chunk_id"], h.get("text", ""))
            row = {"recall@3": recall_at_k(hits, q["relevant"], 3),
                   "recall@5": recall_at_k(hits, q["relevant"], 5),
                   "mrr": mrr(hits, q["relevant"]),
                   "ndcg@5": ndcg_at_k(hits, q["relevant"], 5)}
            for name, value in row.items():
                scores[variant].setdefault(name, []).append(value)
            per.setdefault(q["id"], {})[variant] = {
                "query": text, **row,
                "retrieved": [f"{h['chunk_id']} (p.{h.get('page')}-{h.get('page_end')}, "
                              f"{h.get('score')})" for h in hits]}
    clean = {k: mean(v) for k, v in scores["clean"].items()}
    noisy_ = {k: mean(v) for k, v in scores["typos"].items()}
    delta = {k: (noisy_[k] - clean[k]) if clean.get(k) is not None
             and noisy_.get(k) is not None else None for k in clean}
    return {"k": 5, "n_questions": len(per), "clean": clean, "typos": noisy_,
            "delta": delta, "typo_rate": TYPO_RATE}, per


def _embed_all(client: RagClient, texts: list[str]) -> tuple[list[list[float]], float]:
    vectors: list[list[float]] = []
    elapsed = 0.0
    for start in range(0, len(texts), EMBED_BATCH):
        body = client.embed(texts[start:start + EMBED_BATCH])
        vectors.extend(body["vectors"])
        elapsed += float(body["elapsed_ms"])
    return vectors, elapsed


def module_level(client: RagClient, pairs: list[dict], chunk_texts: dict[str, str],
                 golden: list[dict]) -> dict[str, Any]:
    texts = [t for p in pairs for t in (p["a"], p["b"])]
    vectors, _ = _embed_all(client, texts)
    sims: dict[str, list[float]] = {"paraphrase": [], "unrelated": []}
    per_pair = []
    for i, pair in enumerate(pairs):
        s = cosine(vectors[2 * i], vectors[2 * i + 1])
        sims[pair["kind"]].append(s)
        per_pair.append({"id": pair["id"], "kind": pair["kind"], "cosine": round(s, 4)})
    sample = [t for t in chunk_texts.values() if t][:MAX_TIMED_CHUNKS]
    _, chunk_ms = _embed_all(client, sample) if sample else ([], 0.0)
    probe = [golden[0]["question"]] + sample[:1]
    first, _ = _embed_all(client, probe)
    second, _ = _embed_all(client, probe)
    drift = max((abs(a - b) for v1, v2 in zip(first, second) for a, b in zip(v1, v2)),
                default=0.0)
    para, unrel = mean(sims["paraphrase"]), mean(sims["unrelated"])  # type: ignore[arg-type]
    return {
        "paraphrase_mean": para, "unrelated_mean": unrel,
        "gap": (para - unrel) if para is not None and unrel is not None else None,
        "paraphrase_min": min(sims["paraphrase"], default=None),
        "unrelated_max": max(sims["unrelated"], default=None),
        "n_pairs": {k: len(v) for k, v in sims.items()},
        "embed_ms_per_chunk": chunk_ms / len(sample) if sample else None,
        "n_chunks_timed": len(sample),
        "determinism_max_abs_diff": drift,
        "pairs": per_pair,
    }


def _cites_retrieved(citation: dict, retrieved: list[dict]) -> bool:
    def norm(x: object) -> str:
        return " ".join(str(x or "").split()).lower()
    for r in retrieved:
        if norm(r.get("source")) != norm(citation.get("source")):
            continue
        a, b = norm(citation.get("section")), norm(r.get("section"))
        if a == b or (a and b and (b.startswith(a) or a.startswith(b))):
            return True
    return False


def e2e_level(client: RagClient, golden: list[dict], judge: Judge | None
              ) -> tuple[dict[str, Any], dict[str, dict]]:
    per: dict[str, dict] = {}
    latencies: list[float] = []
    stages: dict[str, list[float]] = {}
    abstain_ok: list[float] = []
    false_abstain: list[float] = []
    matches: list[float] = []
    supported: list[float] = []
    cite_total = cite_valid = 0
    for q in golden:
        body, seconds = client.ask(q["question"])
        latencies.append(seconds)
        for stage, ms in (body.get("stages_ms") or {}).items():
            stages.setdefault(stage, []).append(float(ms))
        answered = bool(body.get("answered_from_context"))
        row: dict[str, Any] = {"answered": answered, "answer": body.get("answer"),
                               "citations": body.get("citations"), "latency_s": seconds,
                               "trace_id": body.get("trace_id"),
                               # the passages the model saw, for hand labelling (label.py)
                               "contexts": [{"chunk_id": c.get("chunk_id"),
                                             "source": c.get("source"), "page": c.get("page"),
                                             "text": c.get("text", "")}
                                            for c in body.get("contexts") or []]}
        if q["type"] == "unanswerable":
            abstain_ok.append(0.0 if answered else 1.0)
        else:
            false_abstain.append(0.0 if answered else 1.0)
            ok = bool(answered and q.get("expect")
                      and re.search(q["expect"], body.get("answer") or "", re.I))
            matches.append(1.0 if ok else 0.0)
            row["answer_match"] = ok
        for citation in body.get("citations") or []:
            cite_total += 1
            cite_valid += _cites_retrieved(citation, body.get("retrieved") or [])
        if judge is not None and answered:
            contexts = [c.get("text", "") for c in body.get("contexts") or []]
            verdict = judge.verdict(q["question"], body.get("answer") or "", contexts)
            row["judge"] = {k: verdict.get(k) for k in ("supported", "unsupported_claims",
                                                       "error") if k in verdict}
            if verdict.get("supported") is not None:
                supported.append(1.0 if verdict["supported"] else 0.0)
        per[q["id"]] = row
    return {
        "faithfulness": mean(supported) if judge is not None else None,  # type: ignore[arg-type]
        "judged": len(supported),
        "abstention_correct": mean(abstain_ok),          # type: ignore[arg-type]
        "n_unanswerable": len(abstain_ok),
        "false_abstention": mean(false_abstain),         # type: ignore[arg-type]
        "answer_match": mean(matches),                   # type: ignore[arg-type]
        "citation_validity": cite_valid / cite_total if cite_total else None,
        "n_citations": cite_total,
        "latency_p50_s": percentile(latencies, 50),
        "latency_p95_s": percentile(latencies, 95),
        "stage_p95_ms": {s: round(percentile(v, 95), 2) for s, v in sorted(stages.items())},
    }, per


# ------------------------------------------------------------------------------ run + write

def run_suite(client: RagClient, golden: list[dict], pairs: list[dict], judge: Judge | None,
              seed: int, label: str, smoke: bool = False) -> dict[str, Any]:
    started = time.time()
    info = client.info()
    chunk_texts: dict[str, str] = {}
    component, per_component = component_level(client, golden, seed, chunk_texts)
    module = module_level(client, pairs, chunk_texts, golden)
    e2e, per_e2e = e2e_level(client, golden, judge)
    golden_bytes = json.dumps(golden, sort_keys=True).encode("utf-8")
    per_question = []
    for q in golden:
        per_question.append({"id": q["id"], "type": q["type"], "author": q.get("author"),
                             "question": q["question"], **per_e2e.get(q["id"], {}),
                             "component": per_component.get(q["id"])})
    return {
        "meta": {"label": label, "ts": time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(started)),
                 "api": client.base_url, "info": info, "seed": seed,
                 "golden_sha256": hashlib.sha256(golden_bytes).hexdigest(),
                 "n_questions": len(golden), "judge_model": getattr(judge, "model", None),
                 "smoke": smoke, "seconds": round(time.time() - started, 1)},
        "module": module,
        "component": component,
        "e2e": e2e,
        "per_question": per_question,
    }


def _fmt(value: Any, pct: bool = False) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.1%}" if pct else f"{value:.4f}"
    return str(value)


def summary_markdown(r: dict[str, Any]) -> str:
    m, c, e, meta = r["module"], r["component"], r["e2e"], r["meta"]
    info = meta["info"]
    lines = [f"# RAGOps suite: {meta['label']} ({meta['ts']})", "",
             f"Release `{info.get('release')}`, collection `{info.get('collection')}` "
             f"(generation {info.get('index_generation')}), embeddings "
             f"`{info.get('embed_model')}` / `{info.get('embed_version')}`, model "
             f"`{info.get('llm_model')}`, prompt `{info.get('prompt_version')}`. "
             f"{meta['n_questions']} golden questions (sha256 {meta['golden_sha256'][:12]}), "
             f"seed {meta['seed']}, judge `{meta['judge_model']}`, {meta['seconds']} s."
             + (" **SMOKE RUN: not for reporting.**" if meta.get("smoke") else ""), "",
             "## Module level (embedding)", "", "| Metric | Value |", "| --- | --- |",
             f"| paraphrase mean cosine ({m['n_pairs'].get('paraphrase', 0)} pairs) | "
             f"{_fmt(m['paraphrase_mean'])} |",
             f"| unrelated mean cosine ({m['n_pairs'].get('unrelated', 0)} pairs) | "
             f"{_fmt(m['unrelated_mean'])} |",
             f"| gap | {_fmt(m['gap'])} |",
             f"| lowest paraphrase / highest unrelated | {_fmt(m['paraphrase_min'])} / "
             f"{_fmt(m['unrelated_max'])} |",
             f"| embedding time per chunk (ms, server side, {m['n_chunks_timed']} chunks) | "
             f"{_fmt(m['embed_ms_per_chunk'])} |",
             f"| determinism: largest difference, same text embedded twice | "
             f"{m['determinism_max_abs_diff']:.3g} |", "",
             f"## Component level (retrieval, k={c['k']}, {c['n_questions']} questions)", "",
             f"| Metric | Clean | With typos (rate {c['typo_rate']}) | Delta |",
             "| --- | --- | --- | --- |"]
    for name in ("recall@3", "recall@5", "mrr", "ndcg@5"):
        lines.append(f"| {name} | {_fmt(c['clean'].get(name))} | {_fmt(c['typos'].get(name))} "
                     f"| {_fmt(c['delta'].get(name))} |")
    lines += ["", "## End-to-end level (answers, cache bypassed)", "",
              "| Metric | Value |", "| --- | --- |",
              f"| faithfulness (judge, {e['judged']} answered) | {_fmt(e['faithfulness'], True)} |",
              f"| abstention correctness ({e['n_unanswerable']} unanswerable) | "
              f"{_fmt(e['abstention_correct'], True)} |",
              f"| false abstention (answerable and hard) | {_fmt(e['false_abstention'], True)} |",
              f"| citation validity ({e['n_citations']} citations) | "
              f"{_fmt(e['citation_validity'], True)} |",
              f"| answer match (golden expect) | {_fmt(e['answer_match'], True)} |",
              f"| latency p50 / p95 (s) | {e['latency_p50_s']:.2f} / {e['latency_p95_s']:.2f} |"]
    for stage, ms in e["stage_p95_ms"].items():
        lines.append(f"| p95 {stage} (ms) | {ms:.1f} |")
    lines += ["", "## Per question", "", "| id | type | author | answered | match | judge | "
              "recall@5 | trace |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for q in r["per_question"]:
        comp = (q.get("component") or {}).get("clean") or {}
        judge = (q.get("judge") or {}).get("supported")
        lines.append(f"| {q['id']} | {q['type']} | {q.get('author')} | {q.get('answered')} | "
                     f"{q.get('answer_match', '')} | {'' if judge is None else judge} | "
                     f"{_fmt(comp.get('recall@5'))} | {q.get('trace_id')} |")
    return "\n".join(lines) + "\n"


def write_results(results: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{results['meta']['ts']}-{results['meta']['label']}"
    json_path = out_dir / f"{stem}.json"
    json_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    md_path = out_dir / f"{stem}.md"
    md_path.write_text(summary_markdown(results), encoding="utf-8")
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the three-level suite once.")
    parser.add_argument("--api", default=os.environ.get("API_URL", "http://localhost:8000"))
    parser.add_argument("--label", default=os.environ.get("LABEL", "run"))
    parser.add_argument("--out", type=Path, default=Path(os.environ.get("RESULTS_DIR",
                                                                        HERE / "results")))
    parser.add_argument("--seed", type=int, default=int(os.environ.get("EVAL_SEED", 42)))
    parser.add_argument("--golden", type=Path, default=HERE / "golden.jsonl")
    parser.add_argument("--pairs", type=Path, default=HERE / "embedding_pairs.jsonl")
    parser.add_argument("--judge-model", default=os.environ.get("JUDGE_MODEL", ""))
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--allow-incomplete-golden", action="store_true",
                        help="smoke run before the group's hand work is in; never reported")
    args = parser.parse_args(argv)

    from check_golden import check, known_doc_ids

    golden = load_jsonl(args.golden)
    problems = check(golden, known_doc_ids())
    if problems and not args.allow_incomplete_golden:
        print("golden set incomplete (eval/check_golden.py):", *problems, sep="\n  - ")
        return 2
    judge = None
    if not args.no_judge:
        key = os.environ.get("LLM_API_KEY", "")
        if not key or not args.judge_model:
            print("the judge needs LLM_API_KEY and --judge-model (or JUDGE_MODEL); "
                  "use --no-judge to skip faithfulness")
            return 2
        judge = Judge(os.environ.get("HOSTED_BASE_URL", "https://openrouter.ai/api/v1"), key,
                      args.judge_model, seed=args.seed)
    results = run_suite(RagClient(args.api), golden, load_jsonl(args.pairs), judge, args.seed,
                        args.label, smoke=bool(problems))
    json_path, md_path = write_results(results, args.out)
    print(md_path.read_text(encoding="utf-8"))
    print(f"results: {json_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
