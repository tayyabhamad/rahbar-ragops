#!/usr/bin/env bash
# Part C and F3: build the candidate collections, evaluate the candidates on api-candidate,
# show the gate failing (release-bad) and passing (release-v2), show a ConfigMap edit
# changing the outcome, promote release-v2 with a rolling update, then push release-v3
# without the gate (the bad release), see it in the traces, and undo it.
source "$(dirname "$0")/lib.sh"

for rel in release-v2 release-bad release-v3; do
  run "c0-reindex-$rel" bash scripts/run_job.sh k8s/ingest-job.yaml \
    INGEST_ARGS="--reindex-from-lake --release $rel"
done

# C1: the candidate (release-v2) on api-candidate
kubectl rollout status deployment/api-candidate -n "$NS" --timeout=600s
run c1-eval-candidate-v2 bash scripts/run_job.sh k8s/eval-job-candidate.yaml

# C2: a candidate the gate stops (release-bad); it never reaches the live api
use_release api-candidate release-bad "release-bad: lexical embedder candidate"
run c2-rollout-candidate-bad kubectl rollout status deployment/api-candidate -n "$NS" --timeout=600s
run c2-eval-candidate-bad bash scripts/run_job.sh k8s/eval-job-candidate.yaml

# F2: the same result, judged again after a ConfigMap edit, then with the thresholds back
run c3-gate-thresholds-before kubectl get configmap gate-thresholds -n "$NS" -o jsonpath='{.data.gate\.yaml}'
kubectl get configmap gate-thresholds -n "$NS" -o json > /tmp/gate-thresholds.json
python3 - <<'PY'
import json
cm = json.load(open("/tmp/gate-thresholds.json"))
cm["data"]["gate.yaml"] = ("max_recall5_drop: 1.0\nmin_faithfulness: 0.0\n"
                           "max_p95_latency_s: 999\nmax_abstention_drop: 1.0\n")
for k in ("resourceVersion", "uid", "creationTimestamp", "managedFields"):
    cm["metadata"].pop(k, None)
json.dump(cm, open("/tmp/gate-thresholds-loose.json", "w"))
PY
run c3-edit-configmap kubectl apply -f /tmp/gate-thresholds-loose.json
run c3-gate-after-edit bash scripts/run_job.sh k8s/jobs/gate-job.yaml
run c3-restore-configmap kubectl apply -f k8s/04-gate-thresholds.yaml
run c3-gate-after-restore bash scripts/run_job.sh k8s/jobs/gate-job.yaml

# F3: the candidate goes back to release-v2 and is released only if its gate passed
# (this check was missing in the first run; see 55-part-c-redo.sh)
use_release api-candidate release-v2 "release-v2: candidate (chunks 400/60)"
kubectl rollout status deployment/api-candidate -n "$NS" --timeout=600s
if ! grep -q "job/eval-candidate: complete" "$OUT/c1-eval-candidate-v2.txt"; then
  echo "release-v2 failed its gate: not promoted; rerun with 55-part-c-redo.sh"; exit 1
fi
use_release api release-v2 "release-v2: chunks 400/60, gate passed"
run f3-rollout-status-v2 kubectl rollout status deployment/api -n "$NS" --timeout=600s
ask f3-ask-after-v2 "What minimum CGPA does an undergraduate need to avoid academic warning?"

# F3: a bad release (release-v3) pushed without the gate, seen in the traces, undone
use_release api release-v3 "release-v3: new embedder, hotfix pushed without the gate"
run f3-rollout-status-v3 kubectl rollout status deployment/api -n "$NS" --timeout=600s
for q in "What attendance is required in lectures?" "How much is the one-time admission fee?" \
         "What is the deadline to withdraw from a course?" "How long is the summer semester?" \
         "What is the paper rechecking fee per course?" "Is smoking allowed on campus?"; do
  ask "f3-ask-v3-$(echo "$q" | tr -cd 'a-z' | head -c 12)" "$q"
done
run f3-trace-summary-v3 kubectl exec -n "$NS" deploy/toolbox -- python -m tools.trace_summary --last 5m
run f3-rollout-history kubectl rollout history deployment/api -n "$NS"
run f3-rollout-undo kubectl rollout undo deployment/api -n "$NS"
run f3-rollout-status-undo kubectl rollout status deployment/api -n "$NS" --timeout=600s
ask f3-ask-after-undo "What minimum CGPA does an undergraduate need to avoid academic warning?"
tid=$(last_trace_id f3-ask-after-undo)
run f3-trace-after-undo trace_json "$tid"

bash scripts/pull_results.sh
mapfile -t cand < <(ls -1 eval/results/cluster/*-candidate.json | sort)
run c4-baseline-vs-candidate-v2 python3 eval/compare.py eval/results/cluster/baseline.json \
  "${cand[0]}" --names baseline release-v2 --out eval/results/c1-baseline-vs-v2.md
