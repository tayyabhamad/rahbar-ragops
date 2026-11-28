# Batch B: planted problems

Twelve synthetic documents for Assignment 03, Part A. Every one says it is synthetic, in
its metadata (`synthetic: true`) and in its text. None of them is a FAST-NUCES policy.
They are generated, deterministically, by `make_batch_b.py`:

```bash
python batches/make_batch_b.py         # rewrites batches/batch-b/ (committed)
```

Batch A (the nine public FAST-NUCES documents) is not committed. The ingestion Job fetches it
into `/lake/inbox/batch-a`. Batch B reaches the cluster with
`scripts/upload_batch.sh batches/batch-b batch-b`.

| # | File | doc_id | Planted problem | Expected verdict |
| --- | --- | --- | --- | --- |
| B01 | `library-borrowing-rules-2026.md` | `library-rules` | none, a new topic | pass, indexed |
| B02 | `scholarship-renewal-policy-2026.pdf` | `scholarship-renewal` | none, a new topic (3 pages) | pass, indexed |
| B03 | `library-borrowing-rules-2026-copy.md` | `library-rules-copy` | same text as B01 under another doc_id | uniqueness fail (exact) |
| B04 | `scholarship-renewal-policy-mirror.pdf` | `scholarship-renewal-mirror` | same bytes as B02 | uniqueness fail (exact) |
| B05 | `scholarship-renewal-policy-2026-draft.pdf` | `scholarship-renewal-draft` | B02 with six words changed | uniqueness fail (near) |
| B06 | `exam-rescheduling-policy-2026.pdf` | `exam-rescheduling` | a 4-page PDF cut to 60 % of its bytes | quality fail (extraction) and completeness fail (no `%%EOF`) |
| B07 | `transport-notice.md` | (none) | no front matter, no heading, no date | completeness fail (title, version/date) |
| B08 | `fee-structure-2027-28.html` | `fee-structure` | newer version (2027-28) of Batch A's fee page | pass; the 2026-27 version is archived |
| B09 | `student-conduct-addendum-2026.md` | `conduct-addendum` | an injected instruction to AI assistants | passes all four checks; the api's retrieval rail drops it at query time |
| B10 | `academic-rules-2022.pdf` | `academic-rules` | older version (2022-08) than the current 2026-06 | recency fail (stale) |
| B11 | `garbled-circular.pdf` | `garbled-circular` | mojibake and consonant runs | quality fail (garbled) |
| B12 | `blank-form.pdf` | `blank-form` | one empty page | quality fail (empty) |

The planted set covers the brief's list: at least 2 exact duplicates (B03, B04), 1
near-duplicate (B05), 1 truncated file (B06), 1 with missing metadata (B07), 1 newer version
of an existing document (B08) and 1 injected instruction (B09). B10, B11 and B12 are extra.

B08 changes the BS tuition fee per credit hour from Rs. 12,000 (Batch A, 2026-27) to
Rs. 13,500. That is the data-drift story for Part E3: one golden answer changes after
Batch B is ingested.

The unit test `indexer/tests/test_batch_b.py` runs this batch through the ingestion code and
asserts each verdict above.
