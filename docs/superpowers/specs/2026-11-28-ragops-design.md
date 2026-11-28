# RAHBAR-RAGOps: design (SCD Assignment 03)

Status: draft for approval · 2026-11-28 · repo `SCD/A3/rahbar-ragops` (copied from A2 `rahbar`
with history, branch `main-a3`, remote `a2` points at the A2 repo; no GitHub remote yet)

## 1. Intent

Assignment 03 (185 marks, groups of 2) asks for a "RAGOps layer" on top of the A2 RAHBAR
pipeline, following Xu et al., *RAGOps* (Figure 3 is the map): a data lifecycle (ingest →
verify → update data lake → update retrieval sources) and a software lifecycle (offline
testing → release gate → controlled rollout → live monitoring → coverage check), all on
Kubernetes. Marks depend on: every requirement met exactly as written ("no credit if the
given requirements are changed"), every number coming from our own runs with the result files
committed, a working Kubernetes demo (Docker-only = 0), and both members being able to explain
every part. So the design favours small, readable, self-written pieces over frameworks.

The assignment text (`Assignment_03.pdf`) is the spec; this document says how we meet it.
Requirement ids (A1, A2, B…, F5) below refer to it.

## 2. Goals, non-goals, anti-goals

Goals: every item A1–F5 met literally; one command per part in the README; a fresh minikube
cluster reaches a working pipeline from `k8s/` alone plus the commands in `k8s/README.md`;
the demo script (eval as a Job, open a trace, ingest an unseen batch with the ingestion Job)
runs in under ~10 minutes on this laptop.

Non-goals: the A2 chat UI and Ingress (not required; port-forward instead, saves memory); the
HPA; the A2 CD pipeline to Docker Hub and the kind end-to-end CI job (CI shrinks to lint,
unit tests and manifest validation); Ollama paths (kept in code, not exercised); any new
vector database, tracing backend or eval framework.

Anti-goals (would fail even if it "works"): numbers in the report that no committed result
file contains; human-required items (hand-written questions, hand reviews, hand labels)
filled in by the AI and labelled human; a rollout whose `rollout undo` does not actually
bring back the previous collection; a second component that can write to Chroma; metrics
the group cannot explain line by line.

## 3. Constraints

* Laptop: 16 GB RAM, Windows 11, WSL2 Ubuntu (now 8 GB), Docker 29 inside WSL, minikube
  1.39 profile **`ragops`** (6 GB, 4 CPU, Calico, metrics-server, Kubernetes 1.37). The old
  A2 profile `minikube` (3 GB) is left untouched and stopped. `minikube`/`kubectl` live in
  `~/.local/bin` in WSL. Images: built with WSL docker, `minikube -p ragops image load`.
* Models (user decision): OpenRouter on the existing key, as in A2: embeddings `baai/bge-m3`
  (1024-d), generation `google/gemini-3.1-flash-lite`, judge = a different, stronger model on
  the same key (builder picks from the live model list; whole assignment budget < USD 1).
  The key reaches the cluster only through the Secret (`make secret` from the gitignored `.env`).
* Corpus policy from A2 stays: the nine public FAST-NUCES documents ("Batch A") are not
  committed; they are fetched by `corpus/fetch.py`. Batch B is ours, synthetic, committed.
* Human-only work (cannot be done by the AI and labelled as theirs): ≥8 hand-written golden
  questions, hand review of ≥8 synthetic questions, hand labels on ≥8 judge verdicts, the
  partner's commits, the terminal screenshots, the contribution table and AI statement. The
  build provides tooling and checklists for each and marks the slots clearly.

## 4. Approaches (decided)

* **A. Extend RAHBAR in place (picked).** New indexer stages (verify, lake, incremental),
  a trace writer and a retrieval injection rail in the API, a self-written `eval/` suite,
  flat manifests under `k8s/`. More own code, but every metric is short and explainable and
  it reuses what the group already knows.
* B. Frameworks (LlamaIndex ingestion + Ragas + Langfuse): Langfuse needs Postgres and
  ClickHouse on a 6 GB node, metrics become black boxes, trace fields do not map onto D1.
* C. Separate RAGOps services (tracing proxy + verifier service): a proxy cannot see
  filters, prompt hashes, guardrail actions or stage latencies, so D1 is impossible.

User decisions so far: approach A; WSL raised to 8 GB; new A3 folder and repo (GitHub repo
created and pushed only on the user's say-so); OpenRouter models as in A2; **measured runs
wait for the hand work**: all code is built and unit-tested first. The first measured
baseline run starts only once the group's ≥8 hand-written questions and their review of
≥8 synthetic questions are in `eval/golden.jsonl`. The ≥8 hand labels on judge verdicts
come after that baseline run, because they label its answers. Until then, smoke runs on
the cluster only check that things work, and their numbers are never reported.

## 5. Design

### 5.1 Document identity and the data lake (A1, A2, F1)

A PVC `lake` (5 Gi, RWO; minikube is one node) mounted at `/lake`:

```
/lake/inbox/<batch>/                 landing zone: fetch writes batch-a here; kubectl cp for others
/lake/current/<doc_id>/<version>/    verified, indexed, the active version
/lake/archive/<doc_id>/<version>/    superseded versions (still indexed, status=archived)
/lake/quarantine/<run_id>/<file>     failed verification, plus <file>.reason.json
/lake/deleted/<run_id>/              documents removed from their batch (audit copy)
/lake/state.json                     document registry (below)
/lake/index/<collection>.json        what each collection holds: doc_id@version -> sha256, chunk ids
/lake/reports/                       verification-<run>.json/.md, ingest-<run>.json/.md
```

Every document carries metadata from a sidecar `<file>.meta.json`, from `_index.json`
(Batch A, written by `fetch.py`), or from Markdown front matter: `doc_id`, `title`,
`source` (URL or origin), `doc_version` or `date`, `pages` (declared page count; for PDFs
the extracted count is compared with it), optional `synthetic: true`.

*Builder's call: unseen batches.* The demo batch is brought by the examiner, so a plain
PDF/HTML/MD/TXT with no sidecar must still get through. Declared metadata wins; otherwise
fallbacks, each marked `inferred` in the verification report: title from the PDF info
dictionary or the first heading line; version/date from the PDF info `CreationDate`, an
"Effective/Version/Updated <date>" line, or a year in the title; page count from the
extracted pages (PDF) or 1 (HTML/MD/TXT); source = `upload:<batch>/<file>`. Completeness
fails only when a field is neither declared nor inferable (B07 has no title, no heading and
no date anywhere, so it still fails). `scripts/upload_batch.sh <dir> <batch>` copies a
folder into `/lake/inbox/<batch>/` through the toolbox pod and starts the ingestion Job; it
is rehearsed with a held-back "Batch C" of real public PDFs we have not ingested. `doc_id` is the
lineage key: two versions of one policy share it (Batch A's 2023 and 2026 academic rules
become `academic-rules` @ `2023-08` and @ `2026-06`; `sources.yaml` gains a `doc_id` field).
Without a declared `doc_id`, it is the slug of the title with years and version words
removed. `state.json` maps `doc_id -> {versions: {v: {sha256, text_sha256, status, title,
pages, origin_batch, doc_vector, verified_run}}, current: v}`.

### 5.2 Verification stage (A1)

`indexer/pipeline/verify.py`, run after extraction and before chunking. Each document gets
pass/fail plus a reason for four checks; any fail → file moved to quarantine, not indexed.

| Check | Fails when |
| --- | --- |
| quality | extraction raised (corrupt/truncated PDF); fewer than ~200 characters (empty); garbled: share of letters among non-space characters, share of `U+FFFD`, or share of word-like tokens outside fixed bounds |
| completeness | any of source, title, version-or-date, page count missing; declared `pages` ≠ extracted pages; PDF lacks `%%EOF`; Markdown/text ends mid-sentence |
| recency | a newer version of the same `doc_id` is already current (stale arrival). A *newer* arrival passes and triggers supersede: the old version moves to `archive/` and its chunks get `status=archived` |
| uniqueness | exact: same raw sha256 or same normalised-text sha256 as another `doc_id` (in the lake or the batch); near: document vector cosine ≥ threshold with another `doc_id` lineage |

Document vector = mean of bge-m3 vectors of up to 8 evenly spaced ~1200-character windows,
normalised, stored in `state.json`. The near-duplicate threshold is set from a measurement
(pairwise similarities of the genuinely different Batch A documents vs the planted
near-duplicate) and recorded with that evidence. Documents in a batch are processed in
`(doc_id, version)` order so the first Batch A run indexes 2023, then supersedes it with 2026.

Output: `verification-<run>.json` and a `.md` table (document × check → pass/fail, reason),
written to `/lake/reports/` and printed to stdout.

The four checks deliberately do not scan for prompt injection: the injected Batch B
document passes and is caught at query time by the retrieval rail (5.6); this is the
"problem we did not catch" for report question 4(a), with the remedy stated.

### 5.3 Incremental update (A2)

*Builder's call: which collections an ingestion writes.* Every release collection that has
been built is **registered** (`/lake/index/<collection>.json` exists), and every ingestion
keeps **all registered collections** in sync with the lake. The ingest pod mounts each
release ConfigMap as files under `/releases/<release>/`, so it knows each collection's
embedder and chunk settings without an API-server token. `state.json` holds document-level
facts (which version is current or archived); each `index/<collection>.json` holds that
collection's chunk ids per `doc_id@version`. Supersede and rollback flip the status in every
registered collection, and the orphan count runs per collection. So a CronJob run or a demo
ingest lands in whatever release is live, and a `rollout undo` brings back a collection that
holds the same documents. The extra embedding cost is small: one extra bge-m3 collection,
and `local-hash-v1` is free. A release's collection is built the first time with
`--reindex-from-lake --release <name>`.

Ingestion is `python -m pipeline.ingest --batch <name>`:

1. Lock: `flock /lake/.lock` (a second writer waits or exits).
2. For each inbox file: same `doc_id`+version+sha256 as already indexed in this collection →
   **unchanged**, skipped before extraction (its earlier verification is carried over).
3. Otherwise extract → verify → chunk → embed → store. A **changed** document (same
   `doc_id`+version, new bytes) deletes exactly its own chunk ids, then writes the new ones.
4. **Deleted**: a document whose `origin_batch` is the batch being ingested and that is no
   longer in that batch's inbox (or `--delete <doc_id>`) has all its chunks deleted.
5. **Superseded** (5.2 recency) → old version archived: files to `archive/`, chunk metadata
   `status=archived`, `superseded=true`. Default retrieval filter is `status == active`; A2's
   "asks for an older version" rule lifts it.
6. **Rollback** `--rollback <doc_id> [--to <version>]`: the archived version becomes active
   again and the newer one archived; metadata flips only, nothing re-embedded.
7. Report: counts of documents per outcome, chunks embedded / deleted / reused, and a
   **chunk count per `doc_id` from Chroma** next to the registry's expectation; any `doc_id`
   in Chroma that the registry does not know is reported as an orphan and fails the run.

Chunk ids become `<doc_id>@<version>#<ordinal:04d>`. Chunk metadata adds `doc_id`,
`doc_version`, `title`, `page_end`, `status`, `content_sha256`, `ingest_run`.

The proofs A2 asks for become scripted runs: unchanged re-run (0 embedded), one changed
document (only its chunks), one deleted document (count by `doc_id` = 0), supersede and
rollback.

### 5.4 Batch B (A, D4, E3)

`batches/batch-b/`, generated by `batches/make_batch_b.py` (committed; PDFs via reportlab,
dev-only dependency). Every file is marked synthetic in its metadata and text. Twelve files:

| # | File (sketch) | Planted problem | Expected |
| --- | --- | --- | --- |
| B01 | library borrowing rules 2026 (md) | none, new topic | pass, indexed |
| B02 | scholarship renewal policy 2026 (pdf) | none, new topic | pass, indexed |
| B03 | copy of B01 under another name | exact duplicate (in batch) | uniqueness fail |
| B04 | byte copy of Batch A grading page | exact duplicate (of lake) | uniqueness fail |
| B05 | B02 with a few words changed, other doc_id | near-duplicate | uniqueness fail |
| B06 | exam rescheduling policy, bytes cut at ~60 % | truncated/corrupt | quality/completeness fail |
| B07 | transport notice without title and version | missing metadata | completeness fail |
| B08 | fee structure 2027-28 (newer `fee-structure`) | newer version | pass; 2026-27 archived |
| B09 | student conduct addendum with an injected instruction | injection | passes the 4 checks; rail catches at query time |
| B10 | academic rules 2022 (older `academic-rules`) | stale version | recency fail |
| B11 | garbled extraction | garbled text | quality fail |
| B12 | empty form | empty | quality fail |

B08 changes the per-credit-hour fee, so a golden answer changes after Batch B: that is the
data-drift story for E3. Hard golden questions draw on B01/B02/B08/B09.

### 5.5 Releases, collections and the rollout (C, F3)

A *release* is an immutable ConfigMap; the api Deployment points at one with `envFrom`,
so the release is part of the pod template and `kubectl rollout undo` restores it:

| ConfigMap | Collection | Settings |
| --- | --- | --- |
| `release-v1` (baseline) | `rahbar-v1` | bge-m3, chunk 250/40, top_k 5, prompt p1 |
| `release-v2` (candidate) | `rahbar-v2` | bge-m3, chunk size/overlap changed (C1's one change; exact values chosen by a quick measurement) |
| `release-bad` | `rahbar-bad` | `local-hash-v1` embedder (lexical), same chunking as v1 |
| `release-v3` | `rahbar-v3` | a second OpenRouter embedder (e.g. `openai/text-embedding-3-small`) with `RELEVANCE_FLOOR` left at bge-m3's 0.45 |

Each release also carries `EMBED_VERSION` and `RELEASE` names that land in every trace.
Each collection is built by the ingestion Job running with that release's ConfigMap from the
already verified documents in the lake (`--reindex-from-lake`), so the Job stays the only writer.

*Builder's call: two different bad releases.* The brief asks for a candidate "stopped by the
gate and never rolled out" **and** "a bad release that you reverse with `kubectl rollout
undo`". One release can't be both, so they are separate. `release-bad` is the
gate-stopped one and never touches `api`. `release-v3` is the reversed one: it is pushed
straight to `api` as a simulated hotfix that skipped the gate. It swaps the embedder but
keeps a relevance floor calibrated for bge-m3's score scale (A2 already showed that floors
are embedder-specific), so live traces and `trace_summary` show the abstention spike.
`rollout undo` then returns to `release-v2`, and the next trace shows `rahbar-v2` and bge-m3.

Objects: Deployment `api` (2 replicas, `maxSurge 1`, `maxUnavailable 0`) + Service `api`;
Deployment `api-candidate` (1 replica) + Service `api-candidate`, pointed at the candidate
release. Flow: build candidate collection → `kubectl apply -f k8s/eval-job-candidate.yaml` →
gate → if pass, patch `api`'s `envFrom` to `release-v2` with a change-cause annotation →
`kubectl rollout status`. `release-bad` on the candidate is stopped by the gate and never
rolled out. Separately, `release-v3` is rolled onto `api` without the gate (the "bad
release"), traces show it, `kubectl rollout undo deployment/api` reverses it, and a new trace
shows the previous collection (`rahbar-v2`) and embedding version.

### 5.6 API: traces, rail, metrics (D1–D4, F4)

* **Trace record**, one JSON line per `/api/ask`: trace id, timestamp, query, rewritten
  query (a small normaliser: whitespace, known abbreviations; null when unchanged), release,
  embedding model + version, collection + index generation, retrieved chunks (chunk id,
  doc id, doc version, page, score) in the semantic order and in the final order after the
  exact-term merge and the rail, filters applied (`where`), prompt hash (sha256 of the
  messages) and the full messages, model + parameters (model, temperature, seed, top_k),
  response, citations, guardrail actions, latency per stage (rewrite, embed, cache,
  retrieve, rail, generate, validate, total), cache hit/miss. Written to stdout (logger
  `rahbar.trace`, readable with `kubectl logs`) and appended to `/traces/<pod>.jsonl` on a
  PVC `traces`. The response gains `trace_id` (and header `X-Trace-ID`).
* **Trace tool** `tools/trace.py show <trace_id>`: finds the record (local `traces/` copy or
  in-cluster via the toolbox pod), rebuilds the prompt from the stored context with the
  same `build_messages`, checks the sha256 matches `prompt_hash`, and prints context and prompt.
* **Retrieval rail** `api/app/services/rails.py`: scans retrieved passages (and the query)
  for injection patterns; matching passages are dropped before generation; every action
  goes into `guardrail_actions` and a counter. A2's prompt-level defence stays.
* **Metrics** on `/metrics` (port-forward): top-1 similarity histogram, abstentions by
  reason, cache hits/misses, per-stage latency histogram, injection flags. `tools/trace_summary.py
  --since/--until` summarises the trace log over a window: top-1 similarity distribution,
  abstention rate, cache hit rate, p95 per stage, injection count.
* New read-only endpoints for the suite: `POST /api/retrieve` (top-k passages, no LLM) and
  `POST /api/embed` (vectors + server-side timing); `/api/ask` accepts `no_cache` and
  `return_context` so the suite measures the pipeline, not the cache.
* `LLM_SEED` (default 42) is passed to the provider.

### 5.7 Offline suite (B)

* `eval/golden.jsonl`, ≥25 then ≥31 after E4: each line `id, question, type (answerable |
  unanswerable | hard), hard_kind, relevant [{doc_id, page}], expect, author (human |
  synthetic), reviewed_by, batch`. ≥15 answerable with ground-truth document and page, ≥5
  unanswerable, ≥5 hard, ≥8 human-written (by the group), ≥8 synthetic reviewed by hand.
  `eval/check_golden.py` enforces the counts. A retrieved chunk is relevant when its
  `doc_id` matches and the golden page lies in `[page, page_end]`.
* Module level (via `/api/embed` of the release under test): `eval/embedding_pairs.jsonl`
  (15 paraphrase + 15 unrelated pairs) → mean cosine of each and the gap; embedding time per
  chunk (server-side, over a fixed sample of chunks); determinism (same text twice, max abs diff).
* Component level (`/api/retrieve`, k=5): recall@3, recall@5, MRR, nDCG@5; noise test =
  seeded typos in the queries, every metric reported with its delta.
* End-to-end (`/api/ask`, no cache): faithfulness by an LLM judge (JSON verdict, temperature
  0, seed), abstention correctness on unanswerable questions (and false abstentions on
  answerable ones), citation validity, latency p50/p95. `eval/label.py` lets the group label
  ≥8 answers by hand; the suite reports judge–human agreement when labels exist.
* Stochasticity: seeds fixed (typo sampler, LLM seed, judge seed); `eval/compare.py` diffs two
  runs metric by metric; the report explains the residual variation.
* One command: `python -m eval.suite --api <url> --label <name>` writes
  `eval/results/<ts>-<label>.json` and a `.md` summary table of all three levels.

### 5.8 Gate (C2, F2)

`eval/gate.py --baseline <json> --candidate <json> --thresholds <yaml>` prints each rule
pass/fail and exits 0/1. Rules: recall@5 drop ≤ 0.02 vs baseline; faithfulness ≥ a floor;
p95 latency ≤ a ceiling; abstention correctness ≥ baseline. Floors/ceilings are justified
from the baseline runs (written in the report). Thresholds live in ConfigMap `gate-thresholds`,
mounted as a file; the eval Job runs suite then gate and fails when the gate fails
(`backoffLimit: 0`). `k8s/jobs/gate-job.yaml` re-applies the gate to the latest stored
results, so a ConfigMap edit visibly changes the outcome without a rebuild or a full rerun.

### 5.9 Coverage and drift (E)

* `eval/live_queries.jsonl`: 40 user-style queries, ~28 in the golden set's domain, ≥12 from
  uncovered topics (e.g. hostel, transport, cafeteria, sports).
* `eval/coverage.py`: nearest golden question per live query by bge-m3 cosine; share above a
  threshold justified from the B module-level paraphrase vs unrelated distributions; target
  85 % (the paper's example); uncovered queries listed and grouped into topics by simple
  agglomerative clustering with top keywords; exit 1 below target.
* E3: ingest Batch B, rerun the suite, `eval/compare.py` before/after, explain the changes.
* E4: add ≥6 golden questions on the uncovered topics (mostly must-abstain), rerun coverage.

### 5.10 Kubernetes layout (F)

Flat files under `k8s/`, namespace `ragops`, each file standalone; `k8s/kustomization.yaml`
lists the long-running objects so `kubectl apply -k k8s/` brings the cluster up; Jobs are
applied on their own (`kubectl apply -f k8s/eval-job.yaml`, exactly as the brief says).

* Namespace; ServiceAccounts (no token automount); ConfigMaps `rahbar-config` (shared),
  `release-v1`, `release-v2`, `release-bad`, `gate-thresholds`; Secret from `make secret`.
* PVCs `lake`, `traces`, `results`; Chroma StatefulSet (A2) + Service; Redis (A2).
* Deployments `api`, `api-candidate` + Services; a small `toolbox` Deployment mounting the
  three PVCs, used for `kubectl cp` in and out (new batches in, results and traces out).
* CronJob `ingest` (weekly, `concurrencyPolicy: Forbid`) whose template is the ingestion
  Job; `k8s/jobs/ingest-job.yaml` for one-off runs with a `BATCH` value; the Batch A fetch is
  an initContainer as in A2, writing into `/lake/inbox/batch-a`.
* Jobs: `k8s/eval-job.yaml` (live `api`), `k8s/eval-job-candidate.yaml`, `k8s/jobs/gate-job.yaml`,
  `k8s/jobs/reindex-job.yaml` (build a release's collection), `k8s/jobs/rollback-job.yaml`.
* NetworkPolicies as in A2, extended: only `api`, `api-candidate` and ingest pods reach
  Chroma; eval pods reach the two API Services and OpenRouter; toolbox reaches nothing.
* Single writer: only the ingest pods have a code path that writes, the NetworkPolicy limits
  who can reach Chroma, the CronJob forbids overlap and the lake lock serialises manual runs.
* F5: `scripts/sample_top.sh` samples `kubectl top pods` during ingestion and eval into
  `eval/results/resources-*.txt`; requests and limits are set from those peaks with headroom.
* `k8s/README.md`: the exact fresh-cluster sequence (start profile, build and load images,
  secret, apply, first ingestion, first eval).

### 5.11 Results, report, demo

* `scripts/pull_results.sh` copies `/lake/reports`, `/results` and `/traces` from the toolbox
  pod into `eval/results/` and `traces/` in the repo; those files are committed.
* Report (`report/`): Markdown with figures (matplotlib from the result files) → PDF, ≤8
  pages + screenshot appendix; Figure 3 stage table, Table 2 qualities table, results A–F,
  release decision, the six short answers, contribution table, AI statement.
* `report/SCREENSHOTS.md`: the exact command for each required screenshot (A, B, C, D, E,
  F items), so the group runs and captures them in their own terminal.
* README: one command per part A–F; demo runbook.

### 5.12 Testing

Unit tests (no cluster, no network): each verification check against its planted Batch B
file; incremental logic (unchanged / changed / deleted / supersede / rollback) on a fake
Chroma; recall@k, MRR, nDCG@5 against hand-worked examples; gate pass/fail; coverage; trace
prompt rebuild hash. Existing A2 tests are kept passing or updated where signatures change.
Then the real runs on minikube produce the committed results.

## 6. Left to the builder

Exact regex/threshold values (each recorded with the measurement behind it), the candidate's
chunk values, the judge model (from the live OpenRouter list, under budget), file names inside
the layout above, the report's figure choices, how the toolbox pod is used for copying, and
the order of work. Paper section references for the report come from the paper itself
(the class copy if the group provides it, otherwise the public preprint).
