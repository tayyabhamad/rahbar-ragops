"""A small, explainable query normaliser (the "rewritten query" in every trace, D1).

It does three things and nothing else: collapse whitespace, and expand the campus
abbreviations that the documents spell out (HoD, w.e.f., sem). The rewritten query is used
for embedding and retrieval; the user's own words still go into the prompt. When nothing
changes, the trace records `rewritten_query: null`.
"""

from __future__ import annotations

import re

_EXPANSIONS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bHoDs\b", re.I), "Heads of Department"),
    (re.compile(r"\bHoD\b", re.I), "Head of Department"),
    (re.compile(r"\bw\.?e\.?f\.?(?=\s|$)", re.I), "with effect from"),
    (re.compile(r"\bsems\b", re.I), "semesters"),
    (re.compile(r"\bsem\b", re.I), "semester"),
]


def rewrite_query(q: str) -> str | None:
    """The normalised query, or None when it equals the stripped input."""
    original = q.strip()
    text = " ".join(original.split())
    for pattern, replacement in _EXPANSIONS:
        text = pattern.sub(replacement, text)
    return None if text == original else text
