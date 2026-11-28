#!/usr/bin/env bash
# Part B again after Batch B (E3 data drift). This run becomes the baseline the release
# gate uses in Part C; the comparison with the first pre-Batch-B run is the drift report.
source "$(dirname "$0")/lib.sh"

run b5-eval-live-after-batch-b bash scripts/run_job.sh k8s/eval-job.yaml
run b6-baseline-after-batch-b bash scripts/run_job.sh k8s/jobs/baseline-job.yaml
bash scripts/pull_results.sh
mapfile -t live < <(ls -1 eval/results/cluster/*-live.json | sort)
run e3-drift python3 eval/compare.py "${live[0]}" "${live[-1]}" \
  --names before-batch-b after-batch-b --out eval/results/e3-drift.md
