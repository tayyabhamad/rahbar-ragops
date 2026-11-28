#!/usr/bin/env bash
# Ask one question through a Service and print the JSON answer (trace_id included).
#   bash scripts/ask.sh "What CGPA avoids academic warning?"            # the live api
#   bash scripts/ask.sh "What CGPA avoids academic warning?" api-candidate
set -euo pipefail
NS=${NS:-ragops}
QUESTION=${1:?usage: ask.sh "<question>" [service]}
SVC=${2:-api}
PORT=${PORT:-18080}
kubectl port-forward -n "$NS" "svc/$SVC" "$PORT:8000" >/dev/null 2>&1 &
PF=$!
trap 'kill $PF 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do curl -sf "localhost:$PORT/healthz" >/dev/null && break; sleep 0.5; done
body=$(python3 -c 'import json,sys; print(json.dumps({"question": sys.argv[1]}))' "$QUESTION")
curl -s -X POST "localhost:$PORT/api/ask" -H 'Content-Type: application/json' -d "$body"
echo
