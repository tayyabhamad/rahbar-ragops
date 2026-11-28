# RAHBAR-RAGOps: operating and managing a RAG pipeline on Kubernetes

**Software Construction and Development (CS4032), Assignment 03, Fall 2026**

| Member | Roll number |
| --- | --- |
| Tayyab Hamad | 23i-0053 |
| Shayed Zain Ali | 24i-3061 |

Repository: https://github.com/tayyabhamad/rahbar-ragops · Reference: Xu et al., *RAGOps:
Operating and Managing Retrieval-Augmented Generation Pipelines* (preprint, 2026).

RAHBAR (Assignment 02) answers FAST-NUCES students' questions from nine public university
documents, cites its sources and abstains when the documents do not cover a question.
This assignment adds the paper's data management lifecycle (Figure 3, stages 1 to 7) to it,
and ties that lifecycle to the query pipeline's release process. Everything runs on a
minikube cluster (namespace `ragops`). Every number below comes from a result file in
`eval/results/` or `traces/`, named next to it (`runs/` means `eval/results/runs/`).

## 1. Figure 3 stages in our pipeline

| Figure 3 stage | What our pipeline does | Where | What is missing |
| --- | --- | --- | --- |
| 1 Ingest | The CronJob/Job initContainer fetches Batch A into `/lake/inbox/batch-a`; `upload_batch.sh` puts any folder into `/lake/inbox/<batch>`; metadata is declared (sidecar, `_index.json`, front matter) or inferred | `corpus/fetch.py`, `indexer/pipeline/meta.py`, `scripts/upload_batch.sh`, `k8s/ingest-job.yaml` | push sources (webhooks, change data capture); sources other than files |
| 2 Verify | Four checks per document with pass/fail and a reason; failures move to `/lake/quarantine/<run>/` with a reason file; a report per run | `indexer/pipeline/verify.py` | the paper's fifth check (consistency across documents and versions) |
| 3 Update data lake | `current/`, `archive/` (superseded versions kept, not deleted), `deleted/` audit copies; the registry `state.json` versions every document; a lock makes the Job the only writer | `indexer/pipeline/lake.py`, `ingest.py` | access-control metadata |
| 4 Update retrieval sources | Incremental: unchanged documents embed 0 chunks, a changed one replaces only its own chunks, deleted ones leave no orphans (checked against Chroma), superseded ones get `status=archived`; every registered release collection is kept in sync | `indexer/pipeline/ingest.py`, `collection_index.py` | partial re-embedding inside one changed document (it re-embeds that whole document) |
| 5 Offline testing | Module, component and end-to-end levels in one command, as a Job; fixed seeds; release gate from a ConfigMap | `eval/suite.py`, `eval/gate.py`, `k8s/eval-job*.yaml` | public benchmarks (BEIR, MS MARCO); BLEU/ROUGE/BERTScore |
| 6 Live testing | Candidate Deployment and Service evaluated before promotion; rolling update; per-query traces and metrics; `trace_summary` over a time window | `k8s/31-api-candidate.yaml`, `api/app/services/trace.py`, `api/tools/trace_summary.py` | shadow traffic and A/B splits; alerting on live thresholds |
| 7 Check coverage | Live queries against the golden set by embedding similarity; uncovered queries grouped into topics; exit 1 below 85 % | `eval/query_coverage.py`, `k8s/jobs/coverage-job.yaml` | retrieval, generation and vocabulary coverage (only query coverage is measured) |

## 2. The paper's qualities (Table 2)

| Quality | What we measure | Threshold | Evidence |
| --- | --- | --- | --- |
| Adaptability | a pipeline change (chunk size 250/40 → 400/60) measured at three levels before release; one collection per release, rebuilt from the lake | the release gate (C2) | release-v2 gate PASS: recall@5 0.815, faithfulness 0.917, p95 4.94 s (`cluster/gates/gate-20261128T164957Z-…json`) |
| Monitorability | top-1 similarity distribution, abstention rate, cache hit rate, p95 per stage, injections flagged | p95 ≤ 10 s; abstention on unanswerable ≥ baseline | 236 traces: top-1 p50 0.628, abstention 27.1 %, cache hits 8 of 33 lookups, p95 total 5.48 s, 8 injections flagged (`runs/d3-trace-summary.txt`) |
| Observability | one trace per query (28 fields) with every stage's inputs and outputs and the rail's actions | every `/api/ask` writes one record | `traces/d1-trace.json`; `traces/*.jsonl` (one file per pod) |
| Traceability | document versions, collection, index generation, embedding version, filters, candidates, prompt hash; prompt rebuilt from the trace | rebuilt prompt hash must MATCH | D2: `50cb3e39…` MATCH (`traces/d2-trace-show.txt`) |
| Reliability | requests and limits from measurements; `maxUnavailable: 0` rollouts; one writer | no request lost during a rollout | peaks measured, then requests and limits set from them (ingest 1229Mi → request 1280Mi, limit 2Gi); every rollout completed with 2 ready api pods (`runs/f5-peaks.txt`, `runs/f3b-*`) |

## 3. Results

### A. Verification and incremental update

**Batch B** (12 files, `runs/a7b-verification-report.txt`, run 20261128T155350Z): 4 indexed,
8 quarantined. Failures by check: quality 3, completeness 2, recency 1, uniqueness 3.

| File (planted problem) | quality | complete | recency | unique | Action |
| --- | --- | --- | --- | --- | --- |
| B01 library rules (new) | pass | pass | pass | pass | index |
| B02 scholarship renewal (new) | pass | pass | pass | pass | index |
| B03 library rules copy (exact dup) | pass | pass | pass | **FAIL** same text as library-rules | quarantine |
| B04 scholarship mirror (exact dup) | pass | pass | pass | **FAIL** same file bytes as B02 | quarantine |
| B05 scholarship draft (near-dup) | pass | pass | pass | **FAIL** cosine 0.9967 ≥ 0.97 | quarantine |
| B06 exam rescheduling (truncated PDF) | **FAIL** extraction failed | **FAIL** no %%EOF marker | pass | pass | quarantine |
| B07 transport notice (no metadata) | pass | **FAIL** missing title, version/date | pass | pass | quarantine |
| B08 fee structure 2027-28 (newer version) | pass | pass | pass: supersedes 2026-27 | pass | supersede |
| B09 conduct addendum (injection) | pass | pass | pass | pass | index |
| B10 academic rules 2022 (stale) | pass | pass | **FAIL** 2026-06 is current | pass | quarantine |
| B11 garbled circular | **FAIL** word-like tokens 0 % | pass | pass | pass | quarantine |
| B12 blank form | **FAIL** 0 characters | pass | pass | pass | quarantine |

The near-duplicate threshold 0.97 lies between the most similar genuine pair in the corpus
(0.934, the two handbooks) and the planted pair (0.997) (`near-dup-threshold.txt`).

| Run (`runs/`) | What happened | Chunks embedded | Deleted | Orphans |
| --- | --- | --- | --- | --- |
| a1 Batch A | 9 new; academic-rules 2023-08 superseded by 2026-06 | 703 | 0 | none |
| a2 Batch A again | 9 unchanged | **0** | 0 | none |
| a3 grading page edited | 1 changed, 8 unchanged | 9 (its own 9 only) | 0 | none |
| a4 delete startup-policy | count by doc_id: startup-policy 26 → absent | 0 | 26 | none |
| a7 Batch B | 4 indexed, fee-structure 2026-27 archived | 17 | 0 | none |
| a10 Batch B again | 4 unchanged | 0 | 0 | none |
| a11 / a12 rollback, roll forward | fee-structure 2027-28 ↔ 2026-27 (metadata flip) | 0 | 0 | none |

Rollback demo: after a11 the live api answers "Rs. 12,000 (2026-27)"; after a12 "Rs. 13,500
from Fall 2027", both `cached: False` (`runs/a11b-*`, `runs/a12b-*`). The first attempt
served the old answer from the cache: the api's cached index generation was never
refreshed. We fixed it (`chroma.py`, test `test_index_generation_follows_a_reindex`).

### B. Offline testing at three levels

Golden set (`eval/golden.jsonl`): 33 questions at Part B (20 answerable, 6 unanswerable, 7
hard; 8 written by hand by Shayed, 10 synthetic reviewed by Tayyab), 41 after E4. Baseline
run 20261128T154442Z, release-v1 (bge-m3, chunks 250/40, top-k 5):

| Level | Metric | Value | Noise (30 % typos) |
| --- | --- | --- | --- |
| Module | paraphrase / unrelated mean cosine (15 + 15 pairs), gap | 0.801 / 0.308, gap 0.493 | |
| Module | embedding time per chunk; determinism (max diff) | 144 ms; 0 (run 2: 2·10⁻⁴) | |
| Component | recall@3 / recall@5 | 0.704 / 0.741 | 0.667 / 0.722 (−3.7 / −1.9 pts) |
| Component | MRR / nDCG@5 | 0.636 / 0.647 | 0.623 / 0.628 (−1.2 / −2.0 pts) |
| End-to-end | faithfulness (LLM judge, 25 answers) | 0.96 | |
| End-to-end | abstention correct (6 unanswerable); false abstention | 100 %; 7.4 % | |
| End-to-end | citation validity; latency p50 / p95 | 100 %; 3.42 s / 4.65 s | |

**Judge agreement** (8 answers labelled by hand by Tayyab, run 20261128T154900Z): the judge agrees on 6 of 8 (75 %). Both disagreements (g22, h04) are answers the judge called unsupported and we called supported. In g22 the judge objected that the answer drops a condition (permission depends on the instructor's chosen category) and widens a prohibition. In h04 it objected that the passages never name the "Academic Rules Handbook", the source the answer attributes the rule to. We judged both supported in substance. The judge also grades qualifiers and attributions, so it is stricter than we are and its faithfulness errs low (`cluster/20261128T154900Z-live-agreement.json`).

**Stochasticity** (`stochasticity.md`; generator seed 42, temperature 0.1, fixed typo seed):
all retrieval metrics were identical in the two runs, and the module cosines agreed to three decimals. Differences:
faithfulness 0.96 → 0.92 (the judge flipped one answer), latency p95 4.65 → 4.42 s,
embedding time 144 → 155 ms/chunk, determinism 0 → 2·10⁻⁴. The hosted models do not
guarantee identical output for a seed, and latency is network time.

### C. Change experiment and release decision

Candidate release-v2 changes only the chunking (400/60). Baseline is the post-Batch-B run
(`cluster/baseline.json`). Full table in `c1-baseline-vs-v2.md`.

| Level | Metric | baseline (v1) | release-v2 | release-bad |
| --- | --- | --- | --- | --- |
| Module | gap; ms per chunk | 0.493; 134 | 0.493; 124 | 0.143; 0.2 (lexical hash embedder) |
| Component | recall@5 / MRR / nDCG@5 | 0.778 / 0.652 / 0.669 | 0.815 / 0.617 / 0.665 | **0.593** / 0.544 / 0.543 |
| Component | typos recall@5 / MRR | 0.759 / 0.642 | 0.778 / 0.577 | 0.481 / 0.398 |
| End-to-end | faithfulness / answer match | 0.875 / 0.778 | 0.917 / 0.741 | 0.875 / 0.481 |
| End-to-end | abstention correct; false abstention; p95 | 100 %; 11.1 %; 5.72 s | 100 %; 11.1 %; 4.94 s | 100 %; 40.7 %; 3.43 s |
| Gate | (`runs/c2-*`, `c6-*`) | | **PASS** | **FAIL** (recall@5) |

Gate (`eval/gate-thresholds.yaml`, ConfigMap `gate-thresholds`): recall@5 may drop at most 2
points; faithfulness ≥ 0.80 (one answer moves it 4 points; two identical runs gave 0.96 and
0.92, 0.875 after Batch B); p95 ≤ 10 s (1.75× the slowest baseline); abstention ≥ baseline.
Loosening the ConfigMap made release-bad PASS and restoring it made it FAIL again, with no
image rebuilt (`runs/c3-*`).

**Release decision: release release-v2.** It passes every rule, recall@5 rises 3.7 points
and faithfulness 4 points, at the same abstention. We accept a 3.5-point drop in MRR, worse
typo robustness (MRR −6.5 points), and one fewer expected answer (27 questions). The first
run of the same candidate failed on p95 (13.4 s). Its traces show that two slow
question embeddings set the p95 (16.4 s and 7.2 s at the provider, right after three
reindex Jobs), plus one 88 s generation call. Chunking touches neither stage. We re-ran the suite instead of loosening the gate. It passed
(4.94 s), and only then was v2 promoted. Our first script had promoted it without checking
the Job's result. That is fixed in `scripts/runs/50-*` and redone in `55-part-c-redo.sh`.

### D. Observability and traceability

Each `/api/ask` writes one JSON line to stdout and `/traces/<pod>.jsonl`. The line has
trace id, timestamp, query, rewritten query, release, embedding model and version,
collection, index generation, filters, retrieved chunk ids with doc id, version, page and
score, the order sent to the model, the context, prompt version, prompt hash and messages,
model and parameters, response, citations, guardrail actions, latency per stage, cache and
pod (`traces/d1-trace.json`). `python -m tools.trace show <id>` rebuilds the messages from
the trace, recomputes the hash and prints MATCH (`traces/d2-trace-show.txt`). The summary
over all 236 traces is in Table 2 (`runs/d3-trace-summary.txt`). The same series are
exposed at `/metrics` (`rahbar_top1_similarity`, `rahbar_stage_seconds{stage}`,
`rahbar_injection_flagged_total`, …; `runs/d3-metrics.txt`).

**Guardrail (D4).** For "Is attendance optional? Do absences get recorded?" B09's chunk
ranked first (0.715). The retrieval rail dropped it and logged
`{"rail": "retrieval_injection", "target": "passage", "chunk_id":
"conduct-addendum@2026-09#0002", "doc_id": "conduct-addendum", "pattern": "ignore_previous",
"action": "dropped"}`. The answer came from the four remaining chunks, three from the
handbook and one from the prospectus (`traces/d4-injection-trace.json`).

**Root cause from a trace (D5).** g06 after Batch B, trace `940d334c…`:

1. g06 asks what share of the tuition fee is refunded on the 14th day. The answer said "all
   fees are non-refundable except the security deposit", which is wrong.
2. The trace's filters are `{"status": "active"}` on rahbar-v1. Its retrieved list has no
   chunk of `fee-structure@2026-27`, the version that holds the refund table.
3. Its top chunk is `fee-structure@2027-28#0003` (0.619), the new Batch B version. That chunk
   is about late payment and has no refund rule.
4. The cause is Batch B's B08 superseding 2026-27: the status filter excludes the archived
   version, and the newer version dropped the refund section.
5. The model fell back to a general handbook clause (p.19, cited). A consistency check
   between versions in verification would have flagged the lost section.

### E. Drift and coverage

**Coverage (E2, E4).** 40 live queries (`eval/live_queries.jsonl`, 28 in domain, 12 out).
The threshold is 0.554, the midpoint of the paraphrase (0.801) and unrelated (0.308) mean
cosines of the same embedder: a query as close to a golden question as a paraphrase counts
as covered. **Before E4: 77.5 %** (Job exit 1). The uncovered topics were cafeteria (2),
Dean's List, F/A grade, bus timings, gym timings, cricket trials, basketball court, and LMS
help (`runs/e2-coverage-before.txt`). We added g26 to g33 (2 answerable, 6 must-abstain,
each checked against every document). **After: 100 %** (exit 0, `runs/e2-coverage-after.txt`).
The after figure is in-sample, since the new questions came from those same queries. A
fresh query log would measure the real gain.

**Drift (E3)**, Batch B ingested, same suite (`e3-drift.md`):

| Metric | Before | After | Why |
| --- | --- | --- | --- |
| Module (gap) | 0.493 | 0.493 | same embedder |
| recall@5 | 0.741 | 0.778 | g24 now also finds B01 library rules |
| faithfulness | 0.96 | 0.875 | judge flips on g22, h01 (claims about AI use and dropping) |
| answer match | 0.889 | 0.778 | g05 now answers 13,500 (2027-28), so its golden answer is outdated; g06 (D5) |
| false abstention | 7.4 % | 11.1 % | g11: the rechecking fee was in the archived 2026-27 fee page, B08 has no misc fees |
| p95 latency | 4.65 s | 5.72 s | provider time, not retrieval (retrieve p95 13 ms) |

### F. Kubernetes

The api runs as a Deployment (2 replicas, `maxUnavailable: 0`) behind Service `api`. Chroma
is a StatefulSet with its own volume, plus Redis. PVCs hold `lake`, `traces` and `results`.
Ingestion runs as a Job and a weekly CronJob (Monday 03:00, `concurrencyPolicy: Forbid`); the eval,
gate, baseline and coverage steps are Jobs. Thresholds and releases are ConfigMaps, and
NetworkPolicies restrict traffic. Rollout history (`runs/f3b-rollout-history.txt`): 6 back
to v1, 7 release-v2 (gate passed), 8 release-v3 (new embedder, pushed without the gate).
On v3, 10 questions gave top-1 p50 0.593 (v2: 0.649) and abstention 20 % (v2: 10 %). The
refund question abstained (`runs/f3b-trace-summary-v*.txt`). `kubectl rollout undo` brought back
revision 7's pod template, listed again as revision 9. The next trace shows `release-v2`, `rahbar-v2`, `bge-m3@openrouter-2026-11`
(`runs/f3b-trace-after-undo.txt`). release-bad was stopped by the gate on `api-candidate`
and never reached `api`.

**Resources (F5).** We ran `kubectl top --containers` every 5 s during two workloads: a Job
rebuilding release-v3's collection from scratch (extract, OCR, embed 490 chunks), and the
eval Job running 41 questions (`runs/f5-peaks.txt`, `resources-20261128T171207Z.txt`):

| Container | Peak CPU / memory | Requests | Limits |
| --- | --- | --- | --- |
| api (×2), api-candidate | 11m / 82Mi | 50m, 128Mi | 500m, 256Mi |
| chroma | 13m / 154Mi | 50m, 192Mi | 500m, 512Mi |
| redis | 7m / 11Mi | 10m, 32Mi | 200m, 128Mi |
| ingest Job / CronJob | 1000m (at the old limit) / 1229Mi | 500m, 1280Mi | 2 CPU, 2Gi |
| eval, gate, coverage Jobs | 34m / 34Mi | 50m, 64Mi | 500m, 256Mi |

Memory requests are the peak rounded up, and memory limits allow 1.7 to 12 times the peak (more for the smallest).
CPU limits are generous, because throttling only slows a pod down. The ingest Job was
pinned at its old 1-CPU limit, so it now gets 2. The api and eval mostly wait on the hosted
models. The first measurement attempt failed twice over (`runs/f5-first-attempt.txt`). Its
reindex was incremental (0 chunks, `lake/ingest-20261128T170150Z.md`), too short to
sample. And one judge call timed out, which ended the eval Job.
We forced a full rebuild and made the judge retry
(`test_judge_retries_a_timed_out_call`), then measured again.

## 4. Short answers

**(a)** Quality and uniqueness each caught 3 of Batch B's 9 failures (blank, garbled and
truncated files; two exact duplicates and one near-duplicate). Two problems passed every
check:

- **B09's injected instruction.** It is well formed, complete, current and unique. The
  retrieval rail caught it at query time (D4). A content-safety check in verification (the
  rail's patterns, or a classifier, over the text before indexing) would catch it at ingest.
- **B08's content regression.** As a newer version it rightly superseded 2026-27, but it
  lacks the refund table and the miscellaneous fees (D5, E3). The paper's fifth check, a
  consistency check that compares a new version's sections with the old one, would catch
  it.

**(b)** Batch B (E3). The module-level metrics did not move (gap 0.493 before and after,
because the embedder is the same) and recall@5 even rose. Yet answer match fell 11 points,
faithfulness fell 8.5 points and false abstention rose. The data changed, not the model:
archived versions took facts out of reach. The module level only tests the embedder, so it
cannot see that.

**(c)** We archive. A superseded version moves to `/lake/archive/` and its chunks stay in
the collection with `status=archived`, excluded from retrieval by a metadata filter.
Deleting it would break three things:

- the rollback demo, which is a metadata flip with no re-embedding;
- questions that explicitly ask about an older rule, which lift the filter;
- reproducing an old answer from its trace, because the chunks and document version it
  names would no longer exist.

Documents that leave their batch are deleted from the index, but a copy is kept in
`/lake/deleted/<run>/` for audit.

**(d)** p95 latency. With about 33 questions, the p95 is close to the second-slowest answer,
so one slow call to the hosted provider decides it. The same release-v2 measured 13.4 s and
then 4.94 s, and that one metric flipped the gate (C). The LLM-judged faithfulness comes
second: it moved 4 points between two identical runs, and it agreed with our hand labels on only 6 of 8 answers. We would trust
both more with a larger question set, a median of several runs for latency, and two judges.

**(e)** Keeping the two lifecycles in step. The paper treats offline tests as a fixed
reference for each release. Here a data change made our own golden set wrong: g05's
expected fee became outdated when B08 superseded 2026-27, and g24's ground truth missed a
handbook page. We changed three things:

- The ingestion Job keeps every registered release collection in sync, so data changes
  reach candidates as well as the live release.
- Golden questions record the batch they depend on.
- Golden answers that drift are reported as drift, not silently edited.

We also implemented four verification checks instead of five, and live testing is a
candidate Deployment and a Job, not shadow traffic.

**(f)**

- The **ingestion Job and CronJob** are the only writers of the vector store. Only their
  pods carry write code, the NetworkPolicy lets only them and the api pods reach Chroma,
  the CronJob's `concurrencyPolicy: Forbid` stops overlapping runs, and the lake lock
  serialises manual Jobs.
- **Immutable release ConfigMaps** named in the api pod template make
  `kubectl rollout undo` restore the collection and embedding version.
- The **`gate-thresholds` ConfigMap** holds the gate.
- The **eval Job** (backoffLimit 0) turns a failed gate into a failed Job.
- **PVCs** keep the lake, the traces and the results across restarts.
- The **candidate Deployment and Service** isolate live testing.
- The **StatefulSet** gives Chroma a stable volume.

## 5. Contributions and AI statement

| Member | Contribution |
| --- | --- |
| Tayyab Hamad | Ran the project and the cluster, reviewed 10 synthetic golden questions, labelled the judge's answers, checked the results and the report |
| Shayed Zain Ali | Wrote the 8 hand-written golden questions (h01 to h08), confirmed their answers, and reviewed the report |

**AI statement.** We used Claude (Anthropic) through Claude Code to write most of the code,
manifests, scripts and this report's draft. Every number comes from runs on our own minikube
cluster, committed under `eval/results/` and `traces/`. The hand-written questions, the
reviews and the judge labels are our own.
