#!/usr/bin/env bash
# Part E: live-query coverage of the golden set, as a Job (threshold from the baseline's
# module level). Run once before and once after adding the E4 golden questions (rebuild
# and reload rahbar-eval in between):   bash scripts/runs/70-part-e-coverage.sh before|after
source "$(dirname "$0")/lib.sh"
when=${1:?usage: 70-part-e-coverage.sh before|after}
run "e2-coverage-$when" bash scripts/run_job.sh k8s/jobs/coverage-job.yaml
bash scripts/pull_results.sh
