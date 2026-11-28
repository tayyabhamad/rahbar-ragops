# RAHBAR-RAGOps: operating and managing a RAG pipeline on Kubernetes

**Software Construction and Development (CS4032), Assignment 03, Fall 2026**

| Member | Roll number |
| --- | --- |
| Tayyab Hamad | 23i-0053 |
| Shayed Zain Ali | 24i-3061 |

Repository: ⟦TBD: GitHub URL⟧ · Reference: Xu et al., *RAGOps: Operating and Managing
Retrieval-Augmented Generation Pipelines* (preprint, 2026).

RAHBAR (Assignment 02) answers FAST-NUCES students' questions from nine public university
documents, cites its sources and abstains when the documents do not cover a question.
This assignment adds the paper's data management lifecycle (Figure 3, stages 1 to 7) to it,
and ties that lifecycle to the query pipeline's release process. Every number below comes
from a result file in `eval/results/` or `traces/`, named next to it.

## 1. Figure 3 stages in our pipeline

| Figure 3 stage | What our pipeline does | Where | What is missing |
| --- | --- | --- | --- |
| 1 Ingest | The CronJob/Job initContainer fetches Batch A into `/lake/inbox/batch-a`; `upload_batch.sh` puts any folder into `/lake/inbox/<batch>`; metadata is declared (sidecar, `_index.json`, front matter) or inferred | `corpus/fetch.py`, `indexer/pipeline/meta.py`, `scripts/upload_batch.sh`, `k8s/ingest-job.yaml` | push sources (webhooks, change data capture); sources other than files |
| 2 Verify | Four checks per document with pass/fail and a reason; failures move to `/lake/quarantine/<run>/` with a reason file; a report per run | `indexer/pipeline/verify.py` | the paper's fifth check (consistency across documents) |
| 3 Update data lake | `current/`, `archive/` (superseded versions kept, not deleted), `deleted/` audit copies; the registry `state.json` versions every document; a lock makes the Job the only writer | `indexer/pipeline/lake.py`, `ingest.py` | access-control metadata |
| 4 Update retrieval sources | Incremental: unchanged documents embed 0 chunks, a changed one replaces only its own chunks, deleted ones leave no orphans (checked against Chroma), superseded ones get `status=archived`; every registered release collection is kept in sync | `indexer/pipeline/ingest.py`, `collection_index.py` | partial re-embedding inside one changed document (it re-embeds that whole document) |
| 5 Offline testing | Module, component and end-to-end levels in one command, as a Job; fixed seeds; release gate from a ConfigMap | `eval/suite.py`, `eval/gate.py`, `k8s/eval-job*.yaml` | standard public benchmarks (BEIR, MS MARCO); BLEU/ROUGE/BERTScore |
| 6 Live testing | Candidate Deployment and Service evaluated before promotion; rolling update; per-query traces and metrics; `trace_summary` over a time window | `k8s/31-api-candidate.yaml`, `api/app/services/trace.py`, `api/tools/trace_summary.py` | shadow traffic and A/B splits; alerting on live thresholds |
| 7 Check coverage | Live queries against the golden set by embedding similarity; uncovered queries grouped into topics; exit 1 below 85 % | `eval/query_coverage.py`, `k8s/jobs/coverage-job.yaml` | retrieval, generation and vocabulary coverage (only query coverage is measured) |

## 2. The paper's qualities (Table 2)

| Quality | What we measure | Threshold | Evidence |
| --- | --- | --- | --- |
| Adaptability | a pipeline change (chunk size) measured at three levels before release; collections rebuilt from the lake per release | release gate (Part C) | ⟦TBD: candidate result + gate files⟧ |
| Monitorability | top-1 similarity distribution, abstention rate, cache hit rate, p95 per stage, injections flagged | p95 ≤ ⟦TBD⟧ s; abstention on unanswerable ≥ baseline | ⟦TBD: trace_summary output⟧ |
| Observability | one trace per query with every stage's inputs and outputs and the rail's actions | every `/api/ask` writes one record | ⟦TBD: traces/ sample⟧ |
| Traceability | document versions, collection, index generation, embedding version, filters, candidates, prompt hash; prompt rebuilt from the trace | rebuilt prompt hash must MATCH | ⟦TBD: D2 output⟧ |
| Reliability | resource requests and limits from measurements; maxUnavailable 0 rollouts; single writer | no failed request during rollout | ⟦TBD: resources file, rollout output⟧ |

## 3. Results

### A. Verification and incremental update

⟦TBD: table of Batch B verdicts (document × check), from `eval/results/lake/verification-<run>.md`⟧

⟦TBD: unchanged re-run (0 chunks embedded), changed document, deleted document (count by
doc_id 0), supersede and rollback, with the run ids⟧

### B. Offline testing at three levels

⟦TBD: module / component / end-to-end table for the baseline; noise test deltas;
judge-human agreement on 8 labels; the two seeded runs and their differences⟧

### C. Change experiment and release decision

⟦TBD: baseline vs candidate at three levels; gate table for release-v2 and release-bad;
the ConfigMap edit that changed the outcome⟧

**Release decision:** ⟦TBD⟧

### D. Observability and traceability

⟦TBD: trace fields; trace_summary over the Part B window; the injection rail on B09⟧

**Root cause from a trace (D5):** ⟦TBD: five lines⟧

### E. Drift and coverage

⟦TBD: coverage before and after (threshold and its justification, uncovered topics); what
changed after Batch B and why⟧

### F. Kubernetes

⟦TBD: rollout status, rollout undo and the trace afterwards; measured resources and the
requests/limits set from them⟧

## 4. Short answers

**(a)** ⟦TBD: the check that caught the most in Batch B (from the run).⟧ No check caught
the injected instruction in B09. It is a well-formed, complete, current and unique document,
so all four checks pass it. The retrieval rail catches it at query time
(`api/app/services/rails.py`) and records the action in the trace. Catching it at ingestion
would need a fifth, content-safety check in verification: the same patterns, or a
classifier, run over the text before indexing.

**(b)** ⟦TBD from the runs.⟧

**(c)** We archive. A superseded version moves to `/lake/archive/` and its chunks stay in
the collection with `status=archived`, excluded from retrieval by a metadata filter.
Deleting it would break three things:
- the rollback demo, which is a metadata flip with no re-embedding;
- questions that explicitly ask about an older rule, which lift the filter;
- reproducing an old answer from its trace, because the chunks and document version it
  names would no longer exist.

Documents that leave their batch are deleted from the index, but a copy is kept in
`/lake/deleted/<run>/` for audit.

**(d)** ⟦TBD: probably faithfulness by the LLM judge, with the agreement numbers.⟧

**(e)** ⟦TBD.⟧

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
| Tayyab Hamad | ⟦TBD: by the group⟧ |
| Shayed Zain Ali | ⟦TBD: by the group⟧ |

**AI statement.** ⟦TBD: by the group, 2 to 3 lines.⟧
