#!/usr/bin/env bash
# Copy what the cluster produced into the repository, to be committed:
#   /lake/reports  -> eval/results/lake/      verification and ingest reports (Part A)
#   /results       -> eval/results/cluster/   suite results, gate decisions, baseline, coverage
#   /traces        -> traces/                 trace logs, one .jsonl per api pod (Part D)
set -euo pipefail
NS=${NS:-ragops}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
pod=$(kubectl get pod -n "$NS" -l app.kubernetes.io/name=toolbox \
      -o jsonpath='{.items[0].metadata.name}')

pull() {    # pull <path in pod> <local dir>
  mkdir -p "$2"
  kubectl exec -n "$NS" "$pod" -- sh -c "test -d '$1' && tar -C '$1' -cf - . || true" \
    | tar -xf - -C "$2"
  echo "$1 -> ${2#"$ROOT"/} ($(find "$2" -type f | wc -l) files)"
}
pull /lake/reports "$ROOT/eval/results/lake"
pull /results "$ROOT/eval/results/cluster"
pull /traces "$ROOT/traces"
