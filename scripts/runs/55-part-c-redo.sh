#!/usr/bin/env bash
# Part C / F3, second pass. The first pass (50-part-c-release.sh) promoted release-v2 even
# though its candidate gate had FAILED on p95 latency: the script did not check the eval
# Job's result. Its traces showed the regression was in the question-embedding call (the
# provider, right after three reindex Jobs), a stage the chunk-size change does not touch.
# This pass puts the live api back on release-v1, re-tests release-v2, promotes it only if
# that eval Job succeeds, then repeats the bad release (release-v3) and its undo.
source "$(dirname "$0")/lib.sh"

use_release api release-v1 "release-v1: back to the baseline (release-v2 had been promoted without a passing gate)"
run c5-rollout-status-back-to-v1 kubectl rollout status deployment/api -n "$NS" --timeout=600s
kubectl rollout status deployment/api-candidate -n "$NS" --timeout=600s

run c6-eval-candidate-v2-retest bash scripts/run_job.sh k8s/eval-job-candidate.yaml
if [ "$(kubectl get job eval-candidate -n "$NS" -o jsonpath='{.status.succeeded}')" != "1" ]; then
  echo "release-v2 did not pass its retest: it is NOT promoted"
  bash scripts/pull_results.sh
  exit 1
fi

QUESTIONS=("What attendance is required in lectures and labs?"
           "What minimum CGPA does an undergraduate need to avoid academic warning?"
           "How many grade points is a B+ worth in a BS program?"
           "If I leave on the 14th day after classes start, what percentage of the tuition fee is refunded?"
           "What is the maximum time allowed to complete a bachelor's degree?"
           "What is the deadline to withdraw from a course?"
           "How much is the one-time admission fee?"
           "What is the paper rechecking fee per course?"
           "Is smoking allowed on campus?"
           "How long is the summer semester?")

use_release api release-v2 "release-v2: chunks 400/60, gate passed on retest"
run f3b-rollout-status-v2 kubectl rollout status deployment/api -n "$NS" --timeout=600s
T_V2=$(date -u +%Y-%m-%dT%H:%M:%SZ)
for i in "${!QUESTIONS[@]}"; do ask "f3b-v2-q$i" "${QUESTIONS[$i]}"; done

use_release api release-v3 "release-v3: new embedder, hotfix pushed without the gate"
run f3b-rollout-status-v3 kubectl rollout status deployment/api -n "$NS" --timeout=600s
for i in "${!QUESTIONS[@]}"; do ask "f3b-v3-q$i" "${QUESTIONS[$i]}"; done
run f3b-trace-summary-v2 kubectl exec -n "$NS" deploy/toolbox -- python -m tools.trace_summary \
  --since "$T_V2" --release release-v2
run f3b-trace-summary-v3 kubectl exec -n "$NS" deploy/toolbox -- python -m tools.trace_summary \
  --since "$T_V2" --release release-v3

run f3b-rollout-history kubectl rollout history deployment/api -n "$NS"
run f3b-rollout-undo kubectl rollout undo deployment/api -n "$NS"
run f3b-rollout-status-undo kubectl rollout status deployment/api -n "$NS" --timeout=600s
ask f3b-ask-after-undo "After how many consecutive semesters below the minimum CGPA is a student's admission closed?"
tid=$(last_trace_id f3b-ask-after-undo)
sleep 2
run f3b-trace-after-undo trace_json "$tid"

bash scripts/pull_results.sh
mapfile -t cand < <(ls -1 eval/results/cluster/*-candidate.json | sort)
run c7-baseline-vs-candidate-v2-retest python3 eval/compare.py eval/results/cluster/baseline.json \
  "${cand[-1]}" --names baseline release-v2 --out eval/results/c1-baseline-vs-v2.md
