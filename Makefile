# RAHBAR-RAGOps. Run from WSL (bash) in the repository: `make` lists the targets.
# The cluster is the minikube profile `ragops` (6 GB); everything lives in namespace `ragops`.

SHELL := /bin/bash
# A gitignored .env (LLM_API_KEY=...) is loaded when present, so `make secret` needs no
# export. The key reaches the cluster only through the Kubernetes Secret.
-include .env
export LLM_API_KEY
NS ?= ragops
PROFILE ?= ragops
TAG ?= dev
PY ?= python3
VENV ?= .venv-linux
BIN := $(abspath $(VENV))/bin
BATCH ?= batch-a
DIR ?= batches/batch-b

.DEFAULT_GOAL := help
.PHONY: help install test lint cluster images secret apply ingest upload eval eval-candidate \
        gate coverage pull top golden

help: ## list the targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  make %-15s %s\n", $$1, $$2}'

install: ## create the Linux venv with the api, indexer and eval dependencies
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -q --upgrade pip
	$(BIN)/pip install -q -r api/requirements-dev.txt -r indexer/requirements-dev.txt reportlab==4.2.5

test: ## unit tests: api, indexer, eval (no cluster, no model, no network)
	cd api && $(BIN)/pytest -q
	cd indexer && $(BIN)/pytest -q
	$(BIN)/pytest -q eval/tests

lint: ## ruff over everything, mypy over the api
	$(BIN)/ruff check api indexer eval batches corpus
	cd api && $(BIN)/mypy app

golden: ## check the golden set (the group's hand work included)
	$(BIN)/python eval/check_golden.py

cluster: ## start the ragops minikube profile with Calico and metrics-server
	minikube start -p $(PROFILE) --driver=docker --cni=calico --memory=6144 --cpus=4
	minikube -p $(PROFILE) addons enable metrics-server

images: ## build rahbar-api, rahbar-indexer and rahbar-eval and load them into minikube
	docker build -t rahbar-api:$(TAG) api
	docker build -f indexer/Dockerfile -t rahbar-indexer:$(TAG) .
	docker build -f eval/Dockerfile -t rahbar-eval:$(TAG) .
	minikube -p $(PROFILE) image load rahbar-api:$(TAG)
	minikube -p $(PROFILE) image load rahbar-indexer:$(TAG)
	minikube -p $(PROFILE) image load rahbar-eval:$(TAG)

secret: ## create the Secret from LLM_API_KEY (shell or .env); never from a file in git
	@test -n "$$LLM_API_KEY" || { echo "put LLM_API_KEY=... in .env or export it first"; exit 1; }
	kubectl create namespace $(NS) --dry-run=client -o yaml | kubectl apply -f -
	kubectl create secret generic rahbar-secret -n $(NS) \
	  --from-literal=LLM_API_KEY="$$LLM_API_KEY" --dry-run=client -o yaml | kubectl apply -f -

apply: ## apply every long-running object (kubectl apply -k k8s/)
	kubectl apply -k k8s/

ingest: ## run the ingestion Job on a batch: make ingest BATCH=batch-b
	bash scripts/run_job.sh k8s/ingest-job.yaml BATCH=$(BATCH)

upload: ## copy a folder into the lake inbox and ingest it: make upload DIR=... BATCH=...
	bash scripts/upload_batch.sh $(DIR) $(BATCH)

eval: ## the Part B suite as a Job against the live api, then the gate
	bash scripts/run_job.sh k8s/eval-job.yaml

eval-candidate: ## the Part B suite as a Job against api-candidate, then the gate
	bash scripts/run_job.sh k8s/eval-job-candidate.yaml

gate: ## re-apply the gate (thresholds from the ConfigMap) to the newest candidate result
	bash scripts/run_job.sh k8s/jobs/gate-job.yaml

coverage: ## live-query coverage as a Job
	bash scripts/run_job.sh k8s/jobs/coverage-job.yaml

pull: ## copy reports, results and traces from the cluster into eval/results and traces/
	bash scripts/pull_results.sh

top: ## sample kubectl top pods every 10 s into eval/results/resources-<ts>.txt (Ctrl-C to stop)
	bash scripts/sample_top.sh
