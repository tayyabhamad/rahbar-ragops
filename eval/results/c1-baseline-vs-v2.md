# baseline vs release-v2

A = `baseline.json`, B = `20261128T163145Z-candidate.json`; difference = B - A.

| Metric | baseline | release-v2 | Difference |
| --- | --- | --- | --- |
| module.determinism_max_abs_diff | 0.0000 | 0.0003 | 0.0003 |
| module.embed_ms_per_chunk | 134.3083 | 188.4793 | 54.1710 |
| module.gap | 0.4930 | 0.4930 | 0.0000 |
| module.n_chunks_timed | 48.0000 | 48.0000 | 0.0000 |
| module.paraphrase_mean | 0.8005 | 0.8006 | 0.0000 |
| module.paraphrase_min | 0.6471 | 0.6472 | 0.0000 |
| module.unrelated_max | 0.3880 | 0.3880 | 0.0000 |
| module.unrelated_mean | 0.3076 | 0.3076 | -0.0000 |
| component.clean.mrr | 0.6525 | 0.6173 | -0.0352 |
| component.clean.ndcg@5 | 0.6695 | 0.6654 | -0.0041 |
| component.clean.recall@3 | 0.7407 | 0.7593 | 0.0185 |
| component.clean.recall@5 | 0.7778 | 0.8148 | 0.0370 |
| component.delta.mrr | -0.0105 | -0.0401 | -0.0296 |
| component.delta.ndcg@5 | -0.0185 | -0.0492 | -0.0307 |
| component.delta.recall@3 | -0.0370 | -0.0185 | 0.0185 |
| component.delta.recall@5 | -0.0185 | -0.0370 | -0.0185 |
| component.k | 5.0000 | 5.0000 | 0.0000 |
| component.n_questions | 27.0000 | 27.0000 | 0.0000 |
| component.typo_rate | 0.3000 | 0.3000 | 0.0000 |
| component.typos.mrr | 0.6420 | 0.5772 | -0.0648 |
| component.typos.ndcg@5 | 0.6510 | 0.6161 | -0.0348 |
| component.typos.recall@3 | 0.7037 | 0.7407 | 0.0370 |
| component.typos.recall@5 | 0.7593 | 0.7778 | 0.0185 |
| e2e.abstention_correct | 1.0000 | 1.0000 | 0.0000 |
| e2e.answer_match | 0.7778 | 0.7407 | -0.0370 |
| e2e.citation_validity | 1.0000 | 1.0000 | 0.0000 |
| e2e.faithfulness | 0.8750 | 0.9583 | 0.0833 |
| e2e.false_abstention | 0.1111 | 0.1111 | 0.0000 |
| e2e.judged | 24.0000 | 24.0000 | 0.0000 |
| e2e.latency_p50_s | 3.3171 | 4.7478 | 1.4307 |
| e2e.latency_p95_s | 5.7239 | 13.3919 | 7.6681 |
| e2e.n_citations | 35.0000 | 41.0000 | 6.0000 |
| e2e.n_unanswerable | 6.0000 | 6.0000 | 0.0000 |
| e2e.stage_p95_ms.embed | 1448.2500 | 6552.9500 | 5104.7000 |
| e2e.stage_p95_ms.generate | 4201.3800 | 4515.5800 | 314.2000 |
| e2e.stage_p95_ms.rail | 1.0600 | 0.8300 | -0.2300 |
| e2e.stage_p95_ms.retrieve | 12.9700 | 14.1600 | 1.1900 |
| e2e.stage_p95_ms.rewrite | 0.0400 | 0.0600 | 0.0200 |
| e2e.stage_p95_ms.total | 5718.6500 | 13388.3500 | 7669.7000 |
| e2e.stage_p95_ms.validate | 0.0900 | 0.1500 | 0.0600 |
