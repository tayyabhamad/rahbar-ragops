"""The trace tool (D2): given a trace id, print the exact context and prompt behind an answer.

    python -m tools.trace show <trace_id> [--dir /traces]       # in the pod
    python -m tools.trace show <trace_id> --dir traces/          # a pulled copy
    kubectl logs deploy/api > logs.txt; python -m tools.trace show <id> --dir logs.txt

It does not just print the stored prompt. It rebuilds the prompt from the stored context
with the pipeline's own `build_messages` (plus the retry suffix when the answer came from a
second attempt) and checks that the sha256 of the rebuilt messages equals the trace's
`prompt_hash`. MATCH proves the context in the trace is exactly what the model saw.

Exit codes: 0 match (or no prompt because the model was not called), 1 mismatch,
2 trace id not found.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from app.providers.llm.prompt import RETRY_SUFFIX, build_messages
from app.schemas import Passage
from app.services.trace import prompt_hash

DEFAULT_DIR = Path("/traces")


def _lines(path: Path) -> Iterator[str]:
    files = sorted(path.glob("*.jsonl")) if path.is_dir() else [path]
    for file in files:
        with file.open(encoding="utf-8", errors="replace") as handle:
            yield from handle


def load_traces(path: Path) -> Iterator[dict[str, Any]]:
    """Trace records from a .jsonl file, a directory of them, or raw `kubectl logs` output
    (anything that is not a JSON object with kind == "trace" is skipped)."""
    for line in _lines(Path(path)):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and record.get("kind") == "trace":
            yield record


def find_trace(path: Path, trace_id: str) -> dict[str, Any] | None:
    return next((t for t in load_traces(path) if t.get("trace_id") == trace_id), None)


def rebuild_messages(trace: dict[str, Any]) -> list[dict[str, str]]:
    passages = [Passage(chunk_id=c["chunk_id"], text=c["text"], source=c["source"],
                        section=c["section"], page=c.get("page"), score=0.0)
                for c in trace.get("context") or []]
    messages = build_messages(trace["query"], passages,
                              bool(trace.get("older_version_requested")))
    params = trace.get("params") or {}
    if int(params.get("attempts") or 1) > 1 and params.get("retry_error"):
        messages = messages[:1] + [{"role": "user", "content": messages[1]["content"]
                                    + RETRY_SUFFIX.format(error=params["retry_error"])}]
    return messages


def show(trace_id: str, path: Path = DEFAULT_DIR) -> int:
    trace = find_trace(Path(path), trace_id)
    if trace is None:
        print(f"trace {trace_id} not found in {path}")
        return 2
    rule = "=" * 78
    print(rule)
    print(f"trace {trace['trace_id']}   {trace.get('ts')}   pod {trace.get('pod')}")
    print(f"release {trace.get('release')}   collection {trace.get('collection')} "
          f"(generation {trace.get('index_generation')})")
    print(f"embedding {trace.get('embed_model')} / {trace.get('embed_version')}   "
          f"model {trace.get('model')} {json.dumps(trace.get('params'))}")
    print(f"query: {trace.get('query')}")
    if trace.get("rewritten_query"):
        print(f"rewritten query: {trace['rewritten_query']}")
    print(f"filters: {json.dumps(trace.get('filters'))}   cache: {trace.get('cache')}")
    for action in trace.get("guardrail_actions") or []:
        print(f"guardrail: {json.dumps(action)}")
    print(rule)
    print("RETRIEVED (candidates, best first):")
    for r in trace.get("retrieved") or []:
        print(f"  {r.get('score'):>7}  {r.get('chunk_id')}  doc {r.get('doc_id')}@"
              f"{r.get('doc_version')}  p.{r.get('page')}-{r.get('page_end')}  "
              f"semantic rank {r.get('semantic_rank')}")
    print(f"order sent to the model: {trace.get('reranked_order')}")
    print(rule)
    if trace.get("prompt") is None:
        reason = "cache hit" if trace.get("cache") == "hit" else \
            f"abstained before generation ({trace.get('abstention_reason')})"
        print(f"No prompt: the model was not called ({reason}).")
        print(f"RESPONSE: {trace.get('response')}")
        return 0
    print("CONTEXT (exactly as sent):")
    for i, c in enumerate(trace.get("context") or [], start=1):
        print(f"--- [{i}] {c['chunk_id']}  {c['source']}  section {c['section']}  "
              f"page {c.get('page')}")
        print(c["text"])
    rebuilt = rebuild_messages(trace)
    print(rule)
    for message in rebuilt:
        print(f"[{message['role'].upper()} PROMPT, rebuilt]")
        print(message["content"])
        print()
    print(rule)
    print(f"RESPONSE: {trace.get('response')}")
    print(f"citations: {json.dumps(trace.get('citations'))}")
    rebuilt_hash = prompt_hash(rebuilt)
    verdict = "MATCH" if rebuilt_hash == trace.get("prompt_hash") else "MISMATCH"
    print(f"prompt hash: {rebuilt_hash} {verdict} (trace has {trace.get('prompt_hash')})")
    return 0 if verdict == "MATCH" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Show the context and prompt of a trace.")
    sub = parser.add_subparsers(dest="command", required=True)
    show_p = sub.add_parser("show", help="print one trace and rebuild its prompt")
    show_p.add_argument("trace_id")
    show_p.add_argument("--dir", type=Path, default=DEFAULT_DIR,
                        help="a traces directory, a .jsonl file, or saved kubectl logs")
    last = sub.add_parser("last", help="print the newest trace ids")
    last.add_argument("-n", type=int, default=5)
    last.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    args = parser.parse_args(argv)
    if args.command == "last":
        traces = sorted(load_traces(args.dir), key=lambda t: t.get("ts", ""))[-args.n:]
        for t in traces:
            print(f"{t['trace_id']}  {t.get('ts')}  {t.get('release')}  "
                  f"{t.get('collection')}  {str(t.get('query'))[:60]}")
        return 0
    return show(args.trace_id, args.dir)


if __name__ == "__main__":
    sys.exit(main())
