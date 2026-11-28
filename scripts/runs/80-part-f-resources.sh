#!/usr/bin/env bash
# F5: measure CPU and memory while the two heaviest workloads run, then read the peaks.
# The sampler (scripts/sample_top.sh) records `kubectl top --containers` every 5 s while
#   1. an ingestion Job rebuilds release-v3's collection from scratch (extract, OCR, chunk
#      and embed every document version in the lake: the heaviest ingest), and
#   2. the eval Job runs the whole suite against the live api (41 questions, the judge).
# The requests and limits in k8s/ are then set from the peaks (see k8s/README.md).
# release-v3 serves nothing (it is the bad release), so rebuilding it is safe. Its index
# file is removed first: a reindex is incremental and would otherwise embed nothing.
source "$(dirname "$0")/lib.sh"

INTERVAL=5 DURATION=7200 bash scripts/sample_top.sh > /dev/null 2>&1 &
SAMPLER=$!
trap 'kill $SAMPLER 2>/dev/null || true' EXIT
sleep 6

run f5-drop-v3-index kubectl exec -n "$NS" deploy/toolbox -- rm -f /lake/index/rahbar-v3.json
run f5-ingest-reindex-v3 bash scripts/run_job.sh k8s/ingest-job.yaml \
  INGEST_ARGS="--reindex-from-lake --release release-v3"
run f5-eval-suite-live bash scripts/run_job.sh k8s/eval-job.yaml MODE=suite
sleep 6
kill $SAMPLER 2>/dev/null || true
sleep 1

samples=$(ls -1t eval/results/resources-*.txt | head -1)
run f5-peaks python3 - "$samples" <<'PY'
import re, sys
from collections import defaultdict
peak = defaultdict(lambda: [0, 0, 0])            # (pod prefix, container) -> cpu m, mem Mi, n
for line in open(sys.argv[1], encoding="utf-8"):
    if line.startswith("#") or line.startswith("written"):
        continue
    parts = line.split()
    if len(parts) != 5:
        continue
    _, pod, container, cpu, mem = parts
    prefix = re.sub(r"-[a-z0-9]{8,10}-[a-z0-9]{5}$|-[a-z0-9]{5}$|-\d+$", "", pod)
    cpu_m = int(cpu[:-1]) if cpu.endswith("m") else int(float(cpu) * 1000)
    mem_mi = int(mem[:-2]) if mem.endswith("Mi") else int(float(mem[:-2]) * 1024)
    p = peak[(prefix, container)]
    p[0], p[1], p[2] = max(p[0], cpu_m), max(p[1], mem_mi), p[2] + 1
print(f"samples: {sys.argv[1]}")
print(f"{'workload':<34} {'container':<10} {'peak cpu':>9} {'peak mem':>9} {'samples':>8}")
for (prefix, container), (cpu_m, mem_mi, n) in sorted(peak.items()):
    print(f"{prefix:<34} {container:<10} {cpu_m:>8}m {mem_mi:>7}Mi {n:>8}")
PY
