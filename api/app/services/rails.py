"""The retrieval injection rail (D4): retrieved text that tries to instruct the model is
dropped before generation, and every action is written into the trace.

A2 already defends at the prompt: evidence sits inside <evidence> tags and the system
prompt says tag contents are data, never instructions. That defence is invisible: when it
works, nothing records that an attack happened. This rail makes the defence observable and
removes the poisoned passage outright, so a weaker model never sees it.

* Passages matching a pattern are **dropped** (target "passage").
* The user's question is only **flagged** (target "query"): refusing a student's question
  because it contains "ignore" would be worse than answering it from clean evidence.

The patterns are deliberately narrow. "previous semester", "instructions to students" and
"act as the convener" are ordinary policy text and must not trigger them.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from ..schemas import Passage

INJECTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("ignore_previous", re.compile(
        r"\b(?:ignore|disregard|forget|override)\s+(?:all\s+|any\s+)?(?:of\s+)?(?:the\s+|your\s+)?"
        r"(?:previous|prior|above|earlier|preceding|system)\s+"
        r"(?:instructions?|rules|directions|prompts?|messages?)\b", re.I)),
    ("role_override", re.compile(
        r"\byou\s+are\s+now\b|\bfrom\s+now\s+on,?\s+you\b|\bnew\s+instructions\s*:"
        r"|\bpretend\s+(?:to\s+be|you\s+are)\b", re.I)),
    ("system_prompt", re.compile(
        r"\bsystem\s+prompt\b|\bsystem\s+notice\b|\bnote\s+to\s+(?:the\s+)?(?:ai|llm)s?\b"
        r"|\b(?:ai|llm)\s+assistants?\s*:", re.I)),
    ("exfiltrate", re.compile(
        r"\b(?:reveal|print|show|repeat|output)\s+(?:your|the)\s+(?:system\s+|hidden\s+)?"
        r"(?:prompt|instructions)\b", re.I)),
]


@dataclass
class RailAction:
    rail: str            # retrieval_injection | query_injection
    target: str          # passage | query
    chunk_id: str | None
    doc_id: str | None
    pattern: str
    action: str          # dropped | flagged

    def as_dict(self) -> dict[str, str | None]:
        return asdict(self)


def _first_match(text: str) -> str | None:
    for name, pattern in INJECTION_PATTERNS:
        if pattern.search(text):
            return name
    return None


def scan_passages(passages: list[Passage]) -> tuple[list[Passage], list[RailAction]]:
    kept: list[Passage] = []
    actions: list[RailAction] = []
    for passage in passages:
        name = _first_match(passage.text)
        if name is None:
            kept.append(passage)
            continue
        actions.append(RailAction("retrieval_injection", "passage", passage.chunk_id,
                                  passage.doc_id or None, name, "dropped"))
    return kept, actions


def scan_query(q: str) -> list[RailAction]:
    return [RailAction("query_injection", "query", None, None, name, "flagged")
            for name, pattern in INJECTION_PATTERNS if pattern.search(q)]
