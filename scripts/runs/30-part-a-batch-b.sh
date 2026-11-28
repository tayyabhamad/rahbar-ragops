#!/usr/bin/env bash
# Part A on Batch B (after the pre-Batch-B baseline): the planted problems through
# verification, the supersede of fee-structure 2026-27 by 2027-28, and the rollback demo.
source "$(dirname "$0")/lib.sh"

run a7-batch-b bash scripts/upload_batch.sh batches/batch-b batch-b
run a7b-verification-report kubectl exec -n "$NS" deploy/toolbox -- sh -c \
  'cat $(ls -t /lake/reports/verification-*.md | head -1)'
ask a7c-ask-fee-after-batch-b "What is the tuition fee per credit hour for BS students?"

run a8-rollback-fee-structure bash scripts/run_job.sh k8s/ingest-job.yaml \
  INGEST_ARGS="--rollback fee-structure"
ask a8b-ask-fee-after-rollback "What is the tuition fee per credit hour for BS students?"

run a9-rollforward-fee-structure bash scripts/run_job.sh k8s/ingest-job.yaml \
  INGEST_ARGS="--rollback fee-structure --to 2027-28"
ask a9b-ask-fee-after-rollforward "What is the tuition fee per credit hour for BS students?"

run a10-batch-b-unchanged bash scripts/run_job.sh k8s/ingest-job.yaml BATCH=batch-b FETCH=false
echo "outputs in $OUT/a7*..a10*"
