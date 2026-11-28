"""Trace records (D1, F4): one JSON line per question, enough to rebuild what happened.

Each record is printed to stdout as one line (so `kubectl logs deploy/api | grep
'"kind": "trace"'` finds it) and appended to `<TRACES_DIR>/<pod>.jsonl` on the traces
PersistentVolumeClaim, one file per pod so replicas never interleave writes. The report
scripts (tools/trace_summary.py) and the trace tool (tools/trace.py) read those files.

A failure to write the file is logged and swallowed: tracing must never turn an answer
into a 500.

Fields (spec 5.6): trace id, timestamp, the query and the rewritten query, the release,
embedding model and version, collection and index generation, the filters, the retrieved
candidates (chunk id, doc id, doc version, page range, score, semantic rank), the order
after the exact-term merge and the rail, the context exactly as sent to the model, the
prompt version, hash and full messages, model and parameters, the response, citations,
guardrail actions, latency per stage and the cache result.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

log = logging.getLogger("rahbar.trace")

STAGES = ("rewrite", "embed", "cache", "retrieve", "rail", "generate", "validate", "total")


class StageClock:
    """Milliseconds per pipeline stage; `total` covers the whole request."""

    def __init__(self) -> None:
        self.ms: dict[str, float] = {}
        self._start = time.perf_counter()

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.ms[name] = round(self.ms.get(name, 0.0)
                                  + (time.perf_counter() - started) * 1000, 2)

    def finish(self) -> dict[str, float]:
        self.ms["total"] = round((time.perf_counter() - self._start) * 1000, 2)
        return dict(self.ms)


def prompt_hash(messages: list[dict[str, str]] | None) -> str | None:
    """sha256 over a canonical JSON form of the messages: same prompt, same hash."""
    if messages is None:
        return None
    canonical = json.dumps(messages, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def new_trace_id() -> str:
    return uuid.uuid4().hex


def build_trace(*, trace_id: str, query: str, rewritten_query: str | None, release: str,
                embed_model: str, embed_version: str, collection: str, index_generation: str,
                filters: dict[str, Any], retrieved: list[dict[str, Any]],
                reranked_order: list[str], context: list[dict[str, Any]],
                older_version_requested: bool, prompt_version: str,
                prompt: list[dict[str, str]] | None, model: str, params: dict[str, Any],
                response: str, citations: list[dict[str, Any]], answered_from_context: bool,
                abstention_reason: str | None, guardrail_actions: list[dict[str, Any]],
                latency_ms: dict[str, float], cache: str, pod: str) -> dict[str, Any]:
    return {
        "kind": "trace",
        "trace_id": trace_id,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "query": query,
        "rewritten_query": rewritten_query,
        "release": release,
        "embed_model": embed_model,
        "embed_version": embed_version,
        "collection": collection,
        "index_generation": index_generation,
        "filters": filters,
        "retrieved": retrieved,
        "reranked_order": reranked_order,
        "context": context,
        "older_version_requested": older_version_requested,
        "prompt_version": prompt_version,
        "prompt_hash": prompt_hash(prompt),
        "prompt": prompt,
        "model": model,
        "params": params,
        "response": response,
        "citations": citations,
        "answered_from_context": answered_from_context,
        "abstention_reason": abstention_reason,
        "guardrail_actions": guardrail_actions,
        "latency_ms": latency_ms,
        "cache": cache,
        "pod": pod,
    }


class TraceWriter:
    def __init__(self, traces_dir: str, pod: str) -> None:
        self.dir = Path(traces_dir) if traces_dir else None
        self.pod = pod

    @property
    def path(self) -> Path | None:
        return self.dir / f"{self.pod}.jsonl" if self.dir else None

    def write(self, trace: dict[str, Any]) -> None:
        line = json.dumps(trace, ensure_ascii=False, default=str)
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
        path = self.path
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError as exc:
            log.warning("trace file write failed; the record is on stdout only",
                        extra={"path": str(path), "error": str(exc)})
