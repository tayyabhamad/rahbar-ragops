# RAHBAR-RAGOps (SCD Assignment 03)

RAHBAR is the grounded RAG service from Assignment 02: it answers FAST-NUCES students'
questions from the university's own documents, with citations, and abstains when the
documents do not cover a question. Assignment 03 adds the RAGOps layer of Xu et al.,
*RAGOps: Operating and Managing Retrieval-Augmented Generation Pipelines*:

* a data lifecycle: ingest, verify, update the data lake, update the retrieval sources;
* a software lifecycle: offline tests at three levels, a release gate, a controlled
  rollout, per-query traces and metrics, and a coverage check against real usage.

It all runs on Kubernetes (minikube profile `ragops`, namespace `ragops`).

Authors: Tayyab Hamad (23i-0053), Shayed Zain Ali (24i-3061).

```
                      ┌───────────── data lifecycle (only writer) ─────────────┐
 nu.edu.pk ─fetch─▶ /lake/inbox ─▶ verify (quality, completeness, recency, uniqueness)
 uploads ─────────▶      │            ├─ fail ─▶ /lake/quarantine/<run>/ + reason
                         │            └─ pass ─▶ /lake/current/<doc>/<ver>/ ─▶ chunk ─▶ embed
                         │                         superseded ─▶ /lake/archive (status=archived)
                         ▼                                                   │
                 ingestion Job / CronJob ────────── writes ───────────▶ chroma (StatefulSet)
                                                                            ▲ reads
 eval Job ─▶ api-candidate (release-v2) ─┐                                  │
           ─▶ api (release-v1, 2 pods) ──┴─ rewrite ▶ embed ▶ cache ▶ retrieve ▶ rail ▶ floor ▶ LLM ▶ cite
                                             │ one JSON trace per query: stdout + /traces/<pod>.jsonl
              gate (ConfigMap thresholds) ◀──┘ metrics: /metrics (top-1 similarity, stages, rails)
```

## Layout

| Path | What |
| --- | --- |
| `indexer/pipeline/` | ingestion: `meta.py` (metadata, inference), `lake.py`, `verify.py` (A1), `ingest.py` + `collection_index.py` + `releases.py` (A2), A2's extract/clean/chunk/embed |
| `api/app/` | the query pipeline; `services/trace.py` (D1), `services/rails.py` (D4), `services/rewrite.py`, `routes/suite.py` (`/api/retrieve`, `/api/embed`, `/api/info`) |
| `api/tools/` | `trace.py` (D2), `trace_summary.py` (D3) |
| `eval/` | `golden.jsonl`, `embedding_pairs.jsonl`, `live_queries.jsonl`, `suite.py` (B), `judge.py`, `gate.py` (C2), `compare.py`, `label.py`, `query_coverage.py` (E), `check_golden.py`, `show_pages.py` |
| `batches/batch-b/` | Batch B: 12 synthetic documents with planted problems (`batches/README.md`) |
| `k8s/` | every manifest; `k8s/README.md` is the fresh-cluster sequence |
| `scripts/` | `run_job.sh`, `upload_batch.sh`, `pull_results.sh`, `sample_top.sh` |
| `eval/results/`, `traces/` | the committed results of our runs |
| `docs/superpowers/` | design and implementation plan; `docs/a2/` keeps the A2 documentation |

## Setup (once)

```bash
# WSL bash, repository root. minikube and kubectl in ~/.local/bin.
export PATH="$HOME/.local/bin:$PATH"
make install            # Linux venv for tests and local scripts
make cluster            # minikube -p ragops: 6 GB, Calico, metrics-server
make images             # rahbar-api, rahbar-indexer, rahbar-eval -> minikube
echo 'LLM_API_KEY=sk-or-v1-...' > .env && make secret   # OpenRouter key, never committed
kubectl apply -k k8s/
```

Then follow `k8s/README.md` for the first ingestion and the first evaluation.

## One command per part

| Part | Command | Output |
| --- | --- | --- |
| A1, A2: ingest Batch A with verification | `bash scripts/run_job.sh k8s/ingest-job.yaml` | Job log; `/lake/reports/verification-<run>.md`, `ingest-<run>.md` |
| A2: rerun on an unchanged corpus | `bash scripts/run_job.sh k8s/ingest-job.yaml` (again) | `chunks embedded: 0`, every document `unchanged` |
| A: Batch B | `make upload DIR=batches/batch-b BATCH=batch-b` | verification report: pass/fail per check, with reasons |
| A2: rollback demo | `bash scripts/run_job.sh k8s/ingest-job.yaml INGEST_ARGS="--rollback fee-structure"` | 2026-27 active again, 2027-28 archived |
| A2: delete a document | `bash scripts/run_job.sh k8s/ingest-job.yaml INGEST_ARGS="--delete <doc_id>"` | chunk count by doc_id = 0, no orphans |
| B: the whole suite | `kubectl apply -f k8s/eval-job.yaml` (or `bash scripts/run_job.sh k8s/eval-job.yaml`) | `/results/<ts>-live.json` and `.md`, three levels |
| B: stochasticity | run B twice, then `python eval/compare.py <run1>.json <run2>.json` | metric-by-metric differences |
| B: judge agreement | `python eval/label.py label <run>.json --labeller "<name>" --n 8`, then `python eval/label.py agreement <run>.json` | `<run>-agreement.json` |
| C1: candidate | `bash scripts/run_job.sh k8s/eval-job-candidate.yaml` | `/results/<ts>-candidate.json` + gate |
| C2: gate | `python eval/gate.py --baseline B.json --candidate C.json --thresholds eval/gate-thresholds.yaml`; on the cluster `bash scripts/run_job.sh k8s/jobs/gate-job.yaml` | `GATE: PASS` / `GATE: FAIL`, exit 0 / 1 |
| D1: a trace | `kubectl logs deploy/api -n ragops \| grep '"kind": "trace"' \| tail -1` | one JSON line |
| D2: trace tool | `kubectl exec -n ragops deploy/toolbox -- python -m tools.trace show <trace_id>` | context, rebuilt prompt, `prompt hash ... MATCH` |
| D3: metrics | `kubectl exec -n ragops deploy/toolbox -- python -m tools.trace_summary --last 2h`; `kubectl port-forward -n ragops svc/api 8000:8000` then `curl localhost:8000/metrics` | top-1 similarity, abstention, cache hit rate, p95 per stage, injections |
| E2, E4: coverage | `bash scripts/run_job.sh k8s/jobs/coverage-job.yaml` (local: `python eval/query_coverage.py --api ... --threshold-from <baseline>.json`) | share covered, uncovered topics; exit 1 below 85 % |
| E3: drift | `python eval/compare.py <before-B>.json <after-B>.json` | what changed after Batch B |
| F: everything on the cluster | `kubectl get all,pvc,configmap,cronjob,job -n ragops` | |
| F3: release and undo | see "Controlled release" in `k8s/README.md` | `kubectl rollout status`, `kubectl rollout undo` |
| F5: resources | `bash scripts/runs/80-part-f-resources.sh` (samples `kubectl top` during a full reindex Job and an eval Job; `make top` samples on its own) | `eval/results/resources-<ts>.txt`, peaks in `eval/results/runs/f5-peaks.txt` |
| Results into git | `make pull` | `eval/results/lake/`, `eval/results/cluster/`, `traces/` |
| G: screenshots, report | `python report/take_screenshots.py` (Windows, cluster running), then `python report/build.py` | `report/screenshots/*.png`, `report/report.pdf` |

The runs behind every number in the report are scripted in order, each step's command
and output kept in `eval/results/runs/<step>.txt`:
- `scripts/runs/00-fresh-namespace.sh`
- `10-part-a-batch-a.sh`, `20-part-b-baseline.sh`, `30-part-a-batch-b.sh`,
  `40-part-b-after-batch-b.sh`
- `50-part-c-release.sh` and `55-part-c-redo.sh`
- `60-part-d-traces.sh`, `70-part-e-coverage.sh before|after`, `80-part-f-resources.sh`

## Tests

```bash
make test      # api, indexer and eval unit tests: stubs and fakes only, no cluster or network
make golden    # the golden set meets the brief's counts (includes the group's hand work)
```

## Models

Generation `google/gemini-3.1-flash-lite` and embeddings `baai/bge-m3` through OpenRouter
(as in A2). The faithfulness judge is `anthropic/claude-haiku-5.5`, a different model family
from the generator. `release-bad` uses the lexical `local-hash-v1` embedder;
`release-v3` uses `openai/text-embedding-3-small`.

## Corpus

Batch A is nine public FAST-NUCES documents, downloaded by the ingestion Job and never
committed (`corpus/sources.yaml`, `corpus/MANIFEST.md`). Batch B is ours and synthetic,
and says so in every file.
