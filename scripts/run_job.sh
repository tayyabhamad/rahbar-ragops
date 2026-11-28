#!/usr/bin/env bash
# Run a Job manifest, wait for it, print its log, exit with its result.
#
#   bash scripts/run_job.sh k8s/eval-job.yaml
#   bash scripts/run_job.sh k8s/ingest-job.yaml BATCH=batch-b
#   bash scripts/run_job.sh k8s/ingest-job.yaml INGEST_ARGS="--rollback fee-structure"
#
# KEY=VALUE arguments set environment variables of every container (and initContainer)
# that already declares them. A Job named in the file is deleted first and recreated, so
# the newest run keeps the plain name (`kubectl logs job/eval`); ingest Jobs get a
# timestamped name instead (ingest-<batch>-<HHMMSS>), so their history stays visible.
set -euo pipefail
NS=${NS:-ragops}
TIMEOUT=${TIMEOUT:-3600}
FILE=${1:?usage: run_job.sh <job.yaml> [KEY=VALUE ...]}
shift
OVERRIDES=("$@")

rendered=$(kubectl create --dry-run=client -o json -f "$FILE")
name=$(python3 - "$rendered" "${OVERRIDES[@]}" <<'PY'
import json, sys, time
job = json.loads(sys.argv[1])
pairs = dict(a.split("=", 1) for a in sys.argv[2:])
spec = job["spec"]["template"]["spec"]
for c in spec.get("initContainers", []) + spec.get("containers", []):
    for env in c.get("env", []):
        if env["name"] in pairs:
            env["value"] = pairs[env["name"]]
            env.pop("valueFrom", None)
# A key that the main containers do not declare (it comes from a ConfigMap via envFrom) is
# added as an explicit env entry, which takes precedence over envFrom.
for c in spec.get("containers", []):
    declared = {e["name"] for e in c.get("env", [])}
    for key, value in pairs.items():
        if key not in declared and key not in {"FETCH", "FETCH_ARGS"}:
            c.setdefault("env", []).append({"name": key, "value": value})
if pairs.get("BATCH") and pairs["BATCH"] != "batch-a" and "FETCH" not in pairs:
    for c in spec.get("initContainers", []):
        for env in c.get("env", []):
            if env["name"] == "FETCH":
                env["value"] = "false"
name = job["metadata"]["name"]
if name == "ingest":
    what = pairs.get("BATCH", "batch-a")
    if pairs.get("INGEST_ARGS"):
        what = pairs["INGEST_ARGS"].split()[0].lstrip("-").split("-")[0]
    name = f"ingest-{what}-{time.strftime('%H%M%S')}"
    job["metadata"]["name"] = name
open("/tmp/rahbar-job.json", "w").write(json.dumps(job))
print(name)
PY
)

kubectl delete job "$name" -n "$NS" --ignore-not-found >/dev/null
kubectl apply -f /tmp/rahbar-job.json >/dev/null
echo "job/$name started in namespace $NS ($(date -u +%H:%M:%SZ)); waiting up to ${TIMEOUT}s"

deadline=$(( $(date +%s) + TIMEOUT ))
status=""
while [ "$(date +%s)" -lt "$deadline" ]; do
  succeeded=$(kubectl get job "$name" -n "$NS" -o jsonpath='{.status.succeeded}' 2>/dev/null || true)
  failed=$(kubectl get job "$name" -n "$NS" -o jsonpath='{.status.failed}' 2>/dev/null || true)
  backoff=$(kubectl get job "$name" -n "$NS" -o jsonpath='{.spec.backoffLimit}' 2>/dev/null || echo 0)
  if [ "${succeeded:-0}" -ge 1 ]; then status=complete; break; fi
  if [ "${failed:-0}" -gt "${backoff:-0}" ]; then status=failed; break; fi
  sleep 5
done

kubectl logs "job/$name" -n "$NS" --all-containers --tail=-1 || true
echo "job/$name: ${status:-timed out}"
[ "$status" = "complete" ]
