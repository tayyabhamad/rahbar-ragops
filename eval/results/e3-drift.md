# before-batch-b vs after-batch-b

A = `20261128T154442Z-live.json`, B = `20261128T155509Z-live.json`; difference = B - A.

| Metric | before-batch-b | after-batch-b | Difference |
| --- | --- | --- | --- |
| module.determinism_max_abs_diff | 0.0000 | 0.0000 | 0.0000 |
| module.embed_ms_per_chunk | 144.1753 | 134.3083 | -9.8670 |
| module.gap | 0.4929 | 0.4930 | 0.0000 |
| module.n_chunks_timed | 48.0000 | 48.0000 | 0.0000 |
| module.paraphrase_mean | 0.8005 | 0.8005 | 0.0000 |
| module.paraphrase_min | 0.6472 | 0.6471 | -0.0000 |
| module.unrelated_max | 0.3880 | 0.3880 | -0.0000 |
| module.unrelated_mean | 0.3076 | 0.3076 | -0.0000 |
| component.clean.mrr | 0.6358 | 0.6525 | 0.0167 |
| component.clean.ndcg@5 | 0.6471 | 0.6695 | 0.0224 |
| component.clean.recall@3 | 0.7037 | 0.7407 | 0.0370 |
| component.clean.recall@5 | 0.7407 | 0.7778 | 0.0370 |
| component.delta.mrr | -0.0123 | -0.0105 | 0.0019 |
| component.delta.ndcg@5 | -0.0195 | -0.0185 | 0.0010 |
| component.delta.recall@3 | -0.0370 | -0.0370 | 0.0000 |
| component.delta.recall@5 | -0.0185 | -0.0185 | 0.0000 |
| component.k | 5.0000 | 5.0000 | 0.0000 |
| component.n_questions | 27.0000 | 27.0000 | 0.0000 |
| component.typo_rate | 0.3000 | 0.3000 | 0.0000 |
| component.typos.mrr | 0.6235 | 0.6420 | 0.0185 |
| component.typos.ndcg@5 | 0.6276 | 0.6510 | 0.0234 |
| component.typos.recall@3 | 0.6667 | 0.7037 | 0.0370 |
| component.typos.recall@5 | 0.7222 | 0.7593 | 0.0370 |
| e2e.abstention_correct | 1.0000 | 1.0000 | 0.0000 |
| e2e.answer_match | 0.8889 | 0.7778 | -0.1111 |
| e2e.citation_validity | 1.0000 | 1.0000 | 0.0000 |
| e2e.faithfulness | 0.9600 | 0.8750 | -0.0850 |
| e2e.false_abstention | 0.0741 | 0.1111 | 0.0370 |
| e2e.judged | 25.0000 | 24.0000 | -1.0000 |
| e2e.latency_p50_s | 3.4219 | 3.3171 | -0.1048 |
| e2e.latency_p95_s | 4.6494 | 5.7239 | 1.0745 |
| e2e.n_citations | 35.0000 | 35.0000 | 0.0000 |
| e2e.n_unanswerable | 6.0000 | 6.0000 | 0.0000 |
| e2e.stage_p95_ms.embed | 1777.5500 | 1448.2500 | -329.3000 |
| e2e.stage_p95_ms.generate | 3552.7100 | 4201.3800 | 648.6700 |
| e2e.stage_p95_ms.rail | 0.9200 | 1.0600 | 0.1400 |
| e2e.stage_p95_ms.retrieve | 11.5200 | 12.9700 | 1.4500 |
| e2e.stage_p95_ms.rewrite | 0.1300 | 0.0400 | -0.0900 |
| e2e.stage_p95_ms.total | 4644.7200 | 5718.6500 | 1073.9300 |
| e2e.stage_p95_ms.validate | 0.3200 | 0.0900 | -0.2300 |
