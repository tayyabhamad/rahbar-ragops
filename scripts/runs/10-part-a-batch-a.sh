#!/usr/bin/env bash
# Part A on Batch A (A1, A2), each step's full output saved to eval/results/runs/:
#   a1  first ingestion of Batch A (fetch, verify, chunk, embed, store)
#   a2  the same Job again on the unchanged corpus: 0 chunks embedded
#   a3  one changed document (a synthetic paragraph appended to the grading page in the
#       inbox): only its own chunks are replaced; then the original is put back (a3b)
#   a4  a deleted document (--delete startup-policy): chunk count by doc_id 0, no orphans;
#       a5 restores it (it is re-fetched on the next Batch A run)
set -euo pipefail
cd "$(dirname "$0")/../.."
NS=ragops
OUT=eval/results/runs; mkdir -p "$OUT"
run() {    # run <label> <command...>: echo the command, run it, keep the output
  local label=$1; shift
  echo "### $label: \$ $*" | tee "$OUT/$label.txt"
  "$@" 2>&1 | grep -vE '"msg": "(embedded|stored|embedding finished)"' | tee -a "$OUT/$label.txt"
}
TB=$(kubectl get pod -n $NS -l app.kubernetes.io/name=toolbox -o jsonpath='{.items[0].metadata.name}')

run a1-ingest-batch-a bash scripts/run_job.sh k8s/ingest-job.yaml
run a2-ingest-unchanged bash scripts/run_job.sh k8s/ingest-job.yaml

kubectl exec -n $NS "$TB" -- sh -c 'cp /lake/inbox/batch-a/grading-page.html /tmp/grading-page.orig.html &&
  sed -i "s#</body>#<p>SYNTHETIC EDIT for the A2 changed-document test: grading appeals go to the Head of Department within seven days.</p></body>#" /lake/inbox/batch-a/grading-page.html &&
  grep -c "SYNTHETIC EDIT" /lake/inbox/batch-a/grading-page.html'
run a3-ingest-changed-grading-page bash scripts/run_job.sh k8s/ingest-job.yaml
kubectl exec -n $NS "$TB" -- sh -c 'cp /tmp/grading-page.orig.html /lake/inbox/batch-a/grading-page.html'
run a3b-ingest-grading-page-restored bash scripts/run_job.sh k8s/ingest-job.yaml

run a4-delete-startup-policy bash scripts/run_job.sh k8s/ingest-job.yaml INGEST_ARGS="--delete startup-policy"
run a5-ingest-restores-startup-policy bash scripts/run_job.sh k8s/ingest-job.yaml
run a6-unchanged-again bash scripts/run_job.sh k8s/ingest-job.yaml
echo "outputs in $OUT/a*.txt"
