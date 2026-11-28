# Demo runbook

The brief: "During the demo you will run your evaluation as a Kubernetes Job, open a trace,
and ingest a small batch of documents you have not seen by running your ingestion Job."
Both members should be able to run and explain every step. Allow about 10 minutes.

## Before the demo (at home, the day before)

```bash
export PATH="$HOME/.local/bin:$PATH"
minikube start -p ragops                      # WSL must have 8 GB (.wslconfig)
kubectl get pods -n ragops                    # chroma, redis, api x2, api-candidate, toolbox Running
kubectl get pvc -n ragops                     # lake, traces, results, redis-data, chroma-data Bound
```

Keep a WSL terminal open during the demo: WSL stops its VM, and minikube with it, when
nothing is running.

## 1. Run the evaluation as a Kubernetes Job (about 3 to 5 minutes)

```bash
kubectl delete job eval -n ragops --ignore-not-found
kubectl apply -f k8s/eval-job.yaml
kubectl get pods -n ragops -l app.kubernetes.io/name=eval -w      # Ctrl-C when Completed
kubectl logs job/eval -n ragops | sed -n '/^# RAGOps suite/,/^## Per question/p'
kubectl logs job/eval -n ragops | tail -8                          # the gate: GATE: PASS / FAIL
```

What to say: the Job runs `eval/suite.py` against the live api Service. Module level is
paraphrase vs unrelated cosine, embedding time and determinism. Component level is
recall@3/5, MRR and nDCG@5, clean and with typos. End-to-end is faithfulness by the judge,
abstention, citation validity and latency. Then `gate.py` compares it with
`/results/baseline.json` using the thresholds from the `gate-thresholds` ConfigMap. A
failed gate fails the Job (backoffLimit 0).

## 2. Open a trace (about 2 minutes)

```bash
kubectl exec -n ragops deploy/toolbox -- python -m tools.trace last -n 5
kubectl exec -n ragops deploy/toolbox -- python -m tools.trace show <trace_id>
```

What to say: every `/api/ask` writes one JSON line to stdout and to `/traces/<pod>.jsonl`.
The record holds the query, the rewritten query, the release, the collection and index
generation, the embedding model and version, the filters, the candidates with doc id,
version, page and score, the order sent to the model, the prompt hash and full prompt, the
model parameters, the answer, the citations, the guardrail actions, the latency per stage
and the cache result. `show` rebuilds the prompt from the stored context and proves it
with the hash (MATCH).

## 3. Ingest an unseen batch with the ingestion Job (about 3 to 5 minutes)

Put the examiner's files in a folder (PDF, HTML, Markdown or text, any names), then:

```bash
bash scripts/upload_batch.sh /mnt/c/Users/<you>/Downloads/demo-batch demo
```

What to say: the files are copied into `/lake/inbox/demo/` on the lake PVC through the
toolbox pod. Then the ingestion Job runs: extraction, metadata (declared, otherwise
inferred and marked "inferred"), the four checks (quality, completeness, recency,
uniqueness), quarantine with a reason file for failures, and chunk/embed/store for the
rest into every registered collection. The report ends with the chunk count per
`doc_id`, read back from Chroma, and the orphan check. Then show that the new content
answers:

```bash
kubectl port-forward -n ragops svc/api 8000:8000 &
curl -s -X POST localhost:8000/api/ask -H 'Content-Type: application/json' \
  -d '{"question":"<a question about the new document>"}' | python3 -m json.tool
```

A document with no title, version or date anywhere is quarantined on purpose (the
completeness check), and the report says which field is missing. Adding a one-line
`<file>.meta.json` (`{"title": ..., "doc_version": ...}`) fixes it.
