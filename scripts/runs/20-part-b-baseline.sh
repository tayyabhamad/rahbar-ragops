#!/usr/bin/env bash
# Part B on the live api (release-v1), before Batch B: the suite twice with the same seeds
# (stochasticity), the first run recorded as the baseline, the two runs compared.
# Needs the group's golden set (eval/check_golden.py passes) baked into rahbar-eval:dev.
set -euo pipefail
cd "$(dirname "$0")/../.."
NS=ragops
OUT=eval/results/runs; mkdir -p "$OUT"
kubectl rollout status deployment/api -n $NS --timeout=600s
for i in 1 2; do
  echo "### b$i: \$ kubectl apply -f k8s/eval-job.yaml" | tee "$OUT/b$i-eval-live.txt"
  bash scripts/run_job.sh k8s/eval-job.yaml 2>&1 | tee -a "$OUT/b$i-eval-live.txt"
done
bash scripts/run_job.sh k8s/jobs/baseline-job.yaml | tee "$OUT/b3-baseline.txt"
bash scripts/pull_results.sh
mapfile -t runs < <(ls -1 eval/results/cluster/*-live.json | sort | tail -n 2)
python3 eval/compare.py "${runs[0]}" "${runs[1]}" --names run1 run2 \
  --out eval/results/stochasticity.md | tee "$OUT/b4-stochasticity.txt"
echo "now: the group labels 8 answers of ${runs[0]} (eval/label.py), then"
echo "     python3 eval/label.py agreement ${runs[0]}"
