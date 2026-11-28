# Hand work for Part B (only the group can do this)

The assignment requires three things done by hand, by you two, not by an AI. The measured
runs wait for items 1 and 2; item 3 comes after the first baseline run.

| # | What | Rule in the brief | Where it goes | Time |
| --- | --- | --- | --- | --- |
| 1 | Write at least 8 golden questions yourselves | "At least 8 questions are written by hand by the group" | new lines in `eval/golden.jsonl`, `"author": "human"` | ~45 min |
| 2 | Review at least 8 of the synthetic questions | "at least 8 synthetic questions are reviewed by hand" | set `"reviewed_by"` on those lines | ~15 min |
| 3 | Label at least 8 judged answers | "label at least 8 answers by hand and report how often the judge agrees" | `python eval/label.py label ...` writes `eval/human_labels.jsonl` | ~10 min |

Check your progress at any time with:

```bash
python eval/check_golden.py      # lists what is still missing; exit 0 when items 1 and 2 are done
```

## 1. Writing your 8 questions

Write questions a FAST student would really ask, in your own words. Mix the types: the set
already has 25 synthetic questions (15 answerable, 5 unanswerable, 5 hard), so any type
works. Good ones are questions you once had yourselves, or questions with a trap (a near
miss, two documents that disagree, a number in a table).

For each question, find the page that answers it, the way the pipeline sees it:

```bash
python eval/show_pages.py --list                                  # documents and page counts
python eval/show_pages.py academic-rules --grep "repeat"          # which pages mention it
python eval/show_pages.py academic-rules --page 12                # read one page
```

Pages are the page index as extracted (1, 2, 3, ...), not the number printed on the page.
When the same text appears on two pages (the 2026 handbook repeats some), give the first
in `page` and the other in `alt_pages`.

Add one line per question to `eval/golden.jsonl` (ids `h01` to `h08`):

```json
{"id": "h01", "question": "Can I take a new course in the summer semester?", "type": "answerable", "hard_kind": null, "relevant": [{"doc_id": "academic-rules", "page": 28}], "expect": "repeat", "author": "human", "reviewed_by": null, "batch": "a", "added_in": "base", "note": "Clause 6.2: summer courses can only be repeat courses."}
```

* `type`: `answerable` (the corpus has the answer), `unanswerable` (it does not: the right
  behaviour is to abstain; `relevant` stays `[]`), or `hard` (paraphrased with no shared
  keywords, needs two chunks, or is about a Batch B document); for hard, set `hard_kind` to
  `paraphrase`, `multi_chunk` or `batch_b`.
* `relevant`: one entry per fact the answer needs, `{"doc_id": ..., "page": ...}`; use
  `"also": [{"doc_id": ..., "page": ...}]` when another document states the same fact.
* `expect`: a short regular expression the correct answer must contain (case is ignored),
  for example `"80\\s?%"` or `"three|\\b3\\b"`; `null` for unanswerable.
* `author` must be `"human"`. Do not use an AI to write these: that is the rule.

## 2. Reviewing synthetic questions

Pick at least 8 lines with `"author": "synthetic"`. For each, check by hand:

1. The question reads like something a student would ask.
2. The answer really is on the page given (open it with `show_pages.py --page`).
3. `expect` matches the correct answer, and only the correct one.
4. For unanswerable ones: search the corpus (`--grep`) and confirm it really is not there.

Fix anything wrong, then set `"reviewed_by": "<your name>"` on that line. If you change a
question, say what you changed in `note`.

## 3. Labelling judge verdicts (after the first baseline run)

The suite uses an LLM judge for faithfulness ("is the answer supported by the retrieved
context?"). The brief asks you to label at least 8 answers yourselves and report how often
the judge agrees with you:

```bash
python eval/label.py label eval/results/<timestamp>-baseline.json --labeller "<your name>" --n 8
python eval/label.py agreement eval/results/<timestamp>-baseline.json
```

`label` shows you the question, the passages the model saw, and its answer, one at a time;
type `y` if every claim in the answer is supported by the passages, `n` if not, `s` to skip.
Decide from the passages only, not from what you know about the university.
