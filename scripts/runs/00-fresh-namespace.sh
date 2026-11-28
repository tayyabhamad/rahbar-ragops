#!/usr/bin/env bash
# Start the measured runs from an empty namespace: deletes ragops (its volumes too: the
# lake, traces, results and Chroma data of earlier smoke runs), then recreates everything
# from k8s/ exactly as k8s/README.md describes. Doubles as the fresh-cluster check (F).
set -euo pipefail
cd "$(dirname "$0")/../.."
OUT=eval/results/runs; mkdir -p "$OUT"
log="$OUT/00-fresh-namespace-$(date -u +%Y%m%dT%H%M%SZ).txt"
{
  echo "\$ kubectl delete namespace ragops --wait=true"
  kubectl delete namespace ragops --ignore-not-found --wait=true
  echo "\$ make secret && kubectl apply -k k8s/"
  make -s secret | sed 's/LLM_API_KEY=[^ ]*/LLM_API_KEY=***/'
  kubectl apply -k k8s/
  kubectl rollout status statefulset/chroma -n ragops --timeout=600s
  kubectl rollout status deployment/redis -n ragops --timeout=300s
  kubectl rollout status deployment/toolbox -n ragops --timeout=300s
  kubectl get all,pvc,configmap,cronjob,job -n ragops
} 2>&1 | tee "$log"
echo "log: $log"
