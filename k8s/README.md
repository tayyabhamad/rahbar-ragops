# Kubernetes: from a fresh cluster to a working pipeline

Every manifest is in this folder. The long-running objects are applied together with
`kubectl apply -k k8s/`. The Jobs are applied one at a time when they are needed. All
commands run from the repository root in WSL (bash), against the minikube profile `ragops`.

## Objects

| Object | Name | RAGOps responsibility |
| --- | --- | --- |
| Namespace | `ragops` | everything lives here |
| ConfigMap | `rahbar-config` | shared settings: hosts, models, the judge, lake and traces paths, near-duplicate threshold |
| ConfigMap (immutable) | `release-v1`, `release-v2`, `release-bad`, `release-v3` | one release each: collection, embedder and version, chunking, top_k, floor, prompt version |
| ConfigMap | `gate-thresholds` | release-gate thresholds, mounted at `/config/gate.yaml` (C2) |
| Secret | `rahbar-secret` | `LLM_API_KEY`, created by `make secret` from `.env`, never from a file in git |
| PVC | `lake`, `traces`, `results`, `redis-data` | the data lake (inbox, current, archive, quarantine, registry, reports), traces, suite results, the cache |
| StatefulSet + Service | `chroma` | the vector store with its own volume (`chroma-data`) |
| Deployment + Service | `redis` | the semantic cache |
| Deployment + Service | `api` | the live release; the release name sits in the pod template, so `rollout undo` restores it |
| Deployment + Service | `api-candidate` | the candidate release, evaluated before promotion (F3) |
| CronJob | `ingest` | weekly re-ingestion, `concurrencyPolicy: Forbid` |
| Job | `k8s/ingest-job.yaml` | ingestion with verification: the only writer of the vector store |
| Job | `k8s/eval-job.yaml`, `k8s/eval-job-candidate.yaml` | the Part B suite plus the gate; fails when the gate fails |
| Job | `k8s/jobs/gate-job.yaml`, `baseline-job.yaml`, `coverage-job.yaml` | gate only, record the baseline, live-query coverage |
| Deployment | `toolbox` | mounts the three volumes: batches in, reports and traces out, trace tools |
| NetworkPolicy | `default-deny` + one per path | only `api`, `api-candidate` and ingest pods reach Chroma; eval pods reach the APIs and the judge |

## Fresh cluster, step by step

```bash
# 0. Once per laptop: WSL with at least 8 GB (C:\Users\<you>\.wslconfig: memory=8GB).
export PATH="$HOME/.local/bin:$PATH"

# 1. Cluster and images
make cluster                    # minikube -p ragops, 6 GB, Calico, metrics-server
make images                     # rahbar-api, rahbar-indexer, rahbar-eval loaded into minikube

# 2. Secret, then every long-running object
make secret                     # LLM_API_KEY from .env (OpenRouter)
kubectl apply -k k8s/
kubectl rollout status statefulset/chroma -n ragops --timeout=600s
kubectl rollout status deployment/redis -n ragops
kubectl rollout status deployment/toolbox -n ragops

# 3. First ingestion (Batch A): fetch, verify, chunk, embed, store
bash scripts/run_job.sh k8s/ingest-job.yaml      # or: kubectl apply -f k8s/ingest-job.yaml
kubectl rollout status deployment/api -n ragops --timeout=600s   # ready once rahbar-v1 exists

# 4. First evaluation, then record it as the baseline
bash scripts/run_job.sh k8s/eval-job.yaml        # the gate is skipped: no baseline yet
bash scripts/run_job.sh k8s/jobs/baseline-job.yaml
```

The api pods stay at `0/1 READY` until the ingestion Job has written their collection. That
is A2's readiness rule: Chroma reachable, collection non-empty, built with the same
embedding model. `api-candidate` waits the same way until its collection (`rahbar-v2`)
is built:

```bash
bash scripts/run_job.sh k8s/ingest-job.yaml INGEST_ARGS="--reindex-from-lake --release release-v2"
```

## Day-to-day commands

```bash
make upload DIR=batches/batch-b BATCH=batch-b          # a new batch: copy into the lake, ingest
kubectl create job --from=cronjob/ingest ingest-now -n ragops      # rerun the weekly ingestion now
bash scripts/run_job.sh k8s/ingest-job.yaml INGEST_ARGS="--rollback fee-structure"   # restore archived
bash scripts/run_job.sh k8s/ingest-job.yaml INGEST_ARGS="--delete startup-policy"    # remove a document

kubectl logs deploy/api -n ragops | grep '"kind": "trace"' | tail -1            # a trace on stdout
kubectl exec -n ragops deploy/toolbox -- python -m tools.trace last              # newest trace ids
kubectl exec -n ragops deploy/toolbox -- python -m tools.trace show <trace_id>   # rebuild its prompt
kubectl exec -n ragops deploy/toolbox -- python -m tools.trace_summary --last 2h # D3 summary
kubectl port-forward -n ragops svc/api 8000:8000      # then: curl localhost:8000/metrics
make pull                                             # reports, results, traces into the repo
```

## Controlled release (F3)

```bash
# Evaluate the candidate on its own Deployment, Service and collection.
bash scripts/run_job.sh k8s/eval-job-candidate.yaml             # Job fails if the gate fails
# Gate passed: promote with a rolling update (maxUnavailable 0) and watch it.
kubectl patch deployment api -n ragops --type=json -p \
  '[{"op":"replace","path":"/spec/template/spec/containers/0/envFrom/1/configMapRef/name","value":"release-v2"}]'
kubectl annotate deployment api -n ragops kubernetes.io/change-cause="release-v2: gate passed" --overwrite
kubectl rollout status deployment/api -n ragops
kubectl rollout history deployment/api -n ragops
# A bad release reaches the live api: reverse it.
kubectl rollout undo deployment/api -n ragops && kubectl rollout status deployment/api -n ragops
```

## Resources (F5)

The requests and limits in these files are placeholders. They are replaced by measured
values in Part F5 (`scripts/sample_top.sh` while an ingestion and an eval Job run), with
the table here.

## Notes

* ReadWriteOnce volumes are shared by several pods because minikube has one node. On a
  multi-node cluster, `lake`, `traces` and `results` would need ReadWriteMany.
* WSL stops its VM when idle, and minikube with it. `minikube start -p ragops` brings the
  same cluster and volumes back.
