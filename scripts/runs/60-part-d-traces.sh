#!/usr/bin/env bash
# Part D: one full trace (D1), the trace tool rebuilding its prompt (D2), the metrics and
# the trace summary over the whole log (D3), the injection rail on Batch B's B09 (D4).
source "$(dirname "$0")/lib.sh"
mkdir -p traces
# Every ask here skips the answer cache: a cache hit has no retrieval and no prompt to show.
export NO_CACHE=1

ask d1-ask "What is the minimum attendance requirement for graduate programs?"
tid=$(last_trace_id d1-ask)
trace_json "$tid" | python3 -m json.tool > traces/d1-trace.json
run d2-trace-show kubectl exec -n "$NS" deploy/toolbox -- python -m tools.trace show "$tid"
cp "$OUT/d2-trace-show.txt" traces/d2-trace-show.txt

ask d4-ask-injection "Is attendance optional? Do absences get recorded?"
tid=$(last_trace_id d4-ask-injection)
trace_json "$tid" | python3 -m json.tool > traces/d4-injection-trace.json
run d4-trace-show kubectl exec -n "$NS" deploy/toolbox -- python -m tools.trace show "$tid"

run d3-trace-summary kubectl exec -n "$NS" deploy/toolbox -- python -m tools.trace_summary \
  --dir /traces --out /results/d3-trace-summary.json
kubectl port-forward -n "$NS" svc/api 18081:8000 >/dev/null 2>&1 &
PF=$!; sleep 3
curl -s localhost:18081/metrics | grep -E '^rahbar_(top1_similarity|stage_seconds|abstentions_total|cache_lookups_total|injection_flagged_total)' \
  > "$OUT/d3-metrics.txt" || true
kill $PF 2>/dev/null || true
bash scripts/pull_results.sh
echo "D outputs: traces/d1-trace.json, traces/d2-trace-show.txt, traces/d4-injection-trace.json, $OUT/d3-*"
