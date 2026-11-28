# rahbar-eval: the offline suite, the release gate and the coverage check, run as Jobs.
#
# The build context is the REPOSITORY ROOT (check_golden.py reads corpus/sources.yaml and
# batches/batch-b for the known doc_ids):
#   docker build -f eval/Dockerfile -t rahbar-eval:dev .
# The root .dockerignore keeps tests, results and caches out of the context.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir httpx==0.28.1 pyyaml==6.0.2

WORKDIR /app/eval
COPY eval/*.py eval/*.jsonl eval/gate-thresholds.yaml eval/run_job.sh ./
COPY corpus/sources.yaml /app/corpus/sources.yaml
COPY batches/batch-b/ /app/batches/batch-b/

RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin app
USER 10001

# MODE: suite-gate (default) | suite | gate | baseline | coverage   (see run_job.sh)
CMD ["sh", "run_job.sh"]
