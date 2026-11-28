# Notes on the RAGOps paper (for the report)

Xu, Weytjens, Zhang, Lu, Weber, Zhu, *RAGOps: Operating and Managing Retrieval-Augmented
Generation Pipelines*. Preprint submitted to Elsevier, not peer reviewed; SSRN abstract
7353461. Our own paraphrases; page numbers are the PDF's "Page X of 19".

## Where things are

| Paper | Page | What we use it for |
| --- | --- | --- |
| 3.2 Process View (3.2.1 query pipeline, 3.2.2 data management, 3.2.3 guardrails) | 5-6 | the two processes; input / dialog / retrieval / output rails (our retrieval rail is an R rail, the query flag an I rail) |
| 4.1 Query processing pipeline, steps a-g (plan, build, test, release, deploy, operate & monitor, analyze & feedback) | 7-8 | (d) release: versioning, staging; (e) deploy: scaling, CI, but data updates need their own lifecycle; (f) operate and monitor: retrieval efficiency, fidelity, drift |
| Figure 3 | 8 | two lanes: a-g "Traditional DevOps / Query processing pipeline", and 1-7 "Specific RAGOps / Data Management": 1 Ingest, 2 Verify, 3 Update data lake, 4 Update retrieval sources, 5 Offline testing, 6 Live testing, 7 Check coverage (1 loops on itself; 1->2->3->4->5; 5->6 and 5->7) |
| 4.2.1 Ingestion | 9 | pull or push, any frequency; includes deletions, updates, format conversion |
| 4.2.2 Verification | 9 | five checks in the paper: quality, completeness, recency, consistency, uniqueness (the brief asks for four, without consistency) |
| 4.2.3 Updating data lake | 9 | single source of truth; archive old versions rather than delete; version every change |
| 4.2.4 Updating retrieval sources | 10 | incremental chunking and embedding; remove deleted or outdated content from the index |
| 4.2.5 Offline testing, Table 1 | 10 | triggered by pipeline changes or data shifts; module / component / end-to-end; fixed seeds for stochasticity |
| 4.2.6 Live testing | 11 | shadow, A/B, staged roll-out; thresholds; a breach sends the system back to offline testing |
| 4.2.7 Coverage checking | 11 | query, retrieval, generation, vocabulary/domain coverage; example: expand the test set if under 85 % of live queries reach a similarity score to test queries (no score given) |
| 5.1 Qualities, Table 2 | 12-13 | adaptability, monitorability, observability, traceability, reliability (definitions in the 5.1 text; Table 2 lists design considerations) |
| 6.2 Lack of standard evaluation metrics | 14 | no standard metrics per component; early choices (chunking, embedding model) ripple downstream and are hard to measure |

## Table 1 (three-level testing)

| Level | Tests | Test data | DevOps metrics | RAG metrics |
| --- | --- | --- | --- | --- |
| Module (embedding) | similarity, drift, efficiency | benchmarks, synthetic | embedding time, memory per embedding | cosine similarity, embedding drift, t-SNE/UMAP |
| Component (retrieval) | rank relevance, noise resilience | BEIR, MS MARCO, production queries | retrieval latency, index update speed | MRR, recall@K, precision@K, nDCG |
| End-to-end (response) | faithfulness, hallucination, correctness | human-labelled data, production logs | pipeline latency, generation time | faithfulness, hallucination rate, BLEU, ROUGE, BERTScore |

## Table 2 (qualities and design considerations)

| Quality | Design considerations in Table 2 | 5.1 in short |
| --- | --- | --- |
| Adaptability | data structure construction; granularity configuration | components (LLM, chunking, embedder) change fast; update retrieval sources automatically on data change or performance drop |
| Monitorability | detect performance degradation (accuracy, latency, relevance); detect data source change; clear, consistent metrics | keep retrieval sources performing well |
| Observability | retrieval: injection attack detection, relevance; generation: context adherence, toxicity, usefulness | log every query, response and component input/output |
| Traceability | versioning; retrieval routing; grounded source | version retrieval sources; record retrieved documents, embedding ids, filters, reranking and the reconstructed prompt |
| Reliability | resource usage; bandwidth | load balancing, auto scaling, prioritisation |
