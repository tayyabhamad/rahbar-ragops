#!/usr/bin/env bash
# Shared helpers for the measured-run scripts. Every step's command and full output are
# kept in eval/results/runs/<label>.txt (the evidence the report quotes).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."
NS=${NS:-ragops}
OUT=eval/results/runs
mkdir -p "$OUT"

run() {    # run <label> <command...>
  local label=$1; shift
  echo "### $label: \$ $*" | tee "$OUT/$label.txt"
  "$@" 2>&1 | grep -vE '"msg": "(embedded|stored|embedding finished)"' | tee -a "$OUT/$label.txt" || true
}

ask() {    # ask <label> <question> [service]: answer summary + the trace id
  local label=$1 question=$2 svc=${3:-api}
  echo "### $label: \$ bash scripts/ask.sh \"$question\" $svc" | tee "$OUT/$label.txt"
  bash scripts/ask.sh "$question" "$svc" | python3 -c '
import json, sys
r = json.load(sys.stdin)
print("answer:", r["answer"])
print("answered_from_context:", r["answered_from_context"], "| cached:", r["cached"])
print("citations:", [(c["source"], c.get("page")) for c in r["citations"]])
print("retrieved:", [(x["doc_id"], x["doc_version"], x["page"], round(x["score"], 3)) for x in r["retrieved"]])
print("trace_id:", r["trace_id"])' | tee -a "$OUT/$label.txt"
}

trace_json() {    # trace_json <trace_id>: the full trace record from the traces volume
  kubectl exec -n "$NS" deploy/toolbox -- sh -c "grep -h '\"trace_id\": \"$1\"' /traces/*.jsonl"
}

last_trace_id() { grep -oE 'trace_id: [0-9a-f]+' "$OUT/$1.txt" | tail -1 | cut -d' ' -f2; }

use_release() {    # use_release <deployment> <release> <change-cause>
  kubectl patch deployment "$1" -n "$NS" --type=json -p \
    "[{\"op\":\"replace\",\"path\":\"/spec/template/spec/containers/0/envFrom/1/configMapRef/name\",\"value\":\"$2\"}]"
  kubectl annotate deployment "$1" -n "$NS" kubernetes.io/change-cause="$3" --overwrite
}
