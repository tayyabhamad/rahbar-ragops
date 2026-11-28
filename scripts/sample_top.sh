#!/usr/bin/env bash
# Sample CPU and memory of every container in the namespace (F5), every INTERVAL seconds,
# for DURATION seconds (or until Ctrl-C), into eval/results/resources-<UTC ts>.txt.
# Run it in a second terminal while an ingestion Job or an eval Job runs, then read the
# peaks with:   sort -k4 -h eval/results/resources-*.txt | tail
set -euo pipefail
NS=${NS:-ragops}
INTERVAL=${INTERVAL:-10}
DURATION=${DURATION:-1800}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
out="$ROOT/eval/results/resources-$(date -u +%Y%m%dT%H%M%SZ).txt"
mkdir -p "$(dirname "$out")"
echo "# kubectl top pods -n $NS --containers, every ${INTERVAL}s; columns: time pod container cpu memory" | tee "$out"
end=$(( $(date +%s) + DURATION ))
while [ "$(date +%s)" -lt "$end" ]; do
  stamp=$(date -u +%H:%M:%S)
  kubectl top pods -n "$NS" --containers --no-headers 2>/dev/null \
    | awk -v t="$stamp" '{print t, $1, $2, $3, $4}' | tee -a "$out"
  sleep "$INTERVAL"
done
echo "written: $out"
