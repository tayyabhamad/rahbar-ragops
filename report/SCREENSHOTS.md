# Screenshots for the appendix

The brief: "Each screenshot shows the command you ran and its output, in the terminal, with
nothing cropped. Label it with the part and item. Screenshots must come from your own
cluster and your own runs."

`python report/take_screenshots.py` (on Windows, with the cluster running) takes them all.
For each label it opens a Windows Terminal window running bash in WSL, in the repository,
runs the command against the cluster and captures the window. Long outputs are shown in
labelled parts ("D1 (2 of 4)"), each the same command piped into `sed -n 'a,bp'`, so that
nothing is cropped. The exact commands are in the script's `SHOTS` list; the table below
says what each shot must show. The images go to `report/screenshots/`, and
`report/build.py` puts them in the appendix in the order of this list.

| Label | What must be visible | Command |
| --- | --- | --- |
| A1 | The verification report for Batch B: every document, pass/fail per check, with reasons | `make upload DIR=batches/batch-b BATCH=batch-b`, then `kubectl exec -n ragops deploy/toolbox -- sh -c 'cat $(ls -t /lake/reports/verification-*.md \| head -1)'` |
| A2 | A second ingestion on an unchanged corpus: 0 chunks embedded, every document unchanged | `bash scripts/run_job.sh k8s/ingest-job.yaml` (run it twice; screenshot the second, the "Ingest report" table) |
| B | The evaluation summary with all three levels | `kubectl logs job/eval -n ragops \| sed -n '/^# RAGOps suite/,/^## Per question/p'` |
| C-fail | The release gate failing | `bash scripts/run_job.sh k8s/eval-job-candidate.yaml` with api-candidate on `release-bad` (the gate table ending in `GATE: FAIL`, `job/eval-candidate: failed`) |
| C-pass | The release gate passing | the same with api-candidate on `release-v2` (`GATE: PASS`, `job/eval-candidate: complete`) |
| D1 | One full trace record | `kubectl logs deploy/api -n ragops \| grep '"kind": "trace"' \| tail -1 \| python3 -m json.tool` |
| D2 | The trace tool rebuilding the prompt for a trace id | `kubectl exec -n ragops deploy/toolbox -- python -m tools.trace show <trace_id>` (the end shows `prompt hash: ... MATCH`) |
| E-before | Coverage before adding the new golden questions | `bash scripts/run_job.sh k8s/jobs/coverage-job.yaml` (share covered, uncovered topics, `COVERAGE: ... < target`) |
| E-after | Coverage after adding them | the same command after rebuilding the eval image with the new golden set |
| F1 | Every object in the namespace | `kubectl get all,pvc,configmap,cronjob,job -n ragops` |
| F2-ingest | The log of a completed ingestion Job | `kubectl logs job/<ingest-job-name> -n ragops --all-containers \| tail -60` (`kubectl get jobs -n ragops` lists the names) |
| F2-eval | The log of a completed evaluation Job | `kubectl logs job/eval -n ragops \| tail -60` |
| F2-configmap | The gate result changing after a ConfigMap edit | `kubectl edit configmap gate-thresholds -n ragops` (loosen one threshold), then `bash scripts/run_job.sh k8s/jobs/gate-job.yaml`; show the before and after runs side by side |
| F3-status | `kubectl rollout status` | `kubectl rollout status deployment/api -n ragops` right after the promotion patch |
| F3-undo | `kubectl rollout undo` and a trace afterwards showing the previous collection and embedding version | `kubectl rollout undo deployment/api -n ragops && kubectl rollout status deployment/api -n ragops`, ask one question, then `kubectl logs deploy/api -n ragops \| grep '"kind": "trace"' \| tail -1 \| python3 -c 'import json,sys; t=json.loads(sys.stdin.read()); print(t["release"], t["collection"], t["embed_model"], t["embed_version"])'` |

Asking one question from the terminal (used by D1 and F3-undo):

```bash
kubectl port-forward -n ragops svc/api 8000:8000 &
curl -s -X POST localhost:8000/api/ask -H 'Content-Type: application/json' \
  -d '{"question":"What minimum CGPA does an undergraduate need to avoid academic warning?"}' | python3 -m json.tool
```
