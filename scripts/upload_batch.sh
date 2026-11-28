#!/usr/bin/env bash
# Put a folder of documents into the data lake and run the ingestion Job on it.
#
#   bash scripts/upload_batch.sh batches/batch-b batch-b
#   bash scripts/upload_batch.sh ~/Downloads/unseen-docs batch-demo      # the demo's batch
#
# Any PDF, HTML, Markdown or text file works. Metadata comes from a <file>.meta.json
# sidecar when there is one; otherwise the ingestion infers title, date and page count
# from the file and marks them "inferred" in the verification report.
# The files land in /lake/inbox/<batch>/ through the toolbox pod (which mounts the lake).
set -euo pipefail
NS=${NS:-ragops}
DIR=${1:?usage: upload_batch.sh <folder> <batch-name> [KEY=VALUE ...]}
BATCH=${2:?usage: upload_batch.sh <folder> <batch-name> [KEY=VALUE ...]}
shift 2       # anything else is passed to run_job.sh as an override
case "$BATCH" in *[!a-z0-9-]*|"") echo "batch name: lower-case letters, digits and - only"; exit 1;; esac

pod=$(kubectl get pod -n "$NS" -l app.kubernetes.io/name=toolbox \
      -o jsonpath='{.items[0].metadata.name}')
kubectl exec -n "$NS" "$pod" -- mkdir -p "/lake/inbox/$BATCH"
# tar keeps file names with spaces intact; kubectl cp would need the same tar in the pod.
tar -C "$DIR" -cf - . | kubectl exec -i -n "$NS" "$pod" -- tar -xf - -C "/lake/inbox/$BATCH"
echo "inbox /lake/inbox/$BATCH now holds:"
kubectl exec -n "$NS" "$pod" -- ls -la "/lake/inbox/$BATCH"

bash "$(dirname "$0")/run_job.sh" k8s/ingest-job.yaml BATCH="$BATCH" FETCH=false "$@"
