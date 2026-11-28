"""Metric functions for the offline suite. Each one is short enough to check by hand.

Relevance (component level). A golden question lists the facts its answer needs, each as
`{"doc_id", "page"}`, optionally with `alt_pages` (the same doc repeats the text on another
page) and `also` (another document states the same fact). A retrieved chunk covers pages
`page..page_end`; it is relevant to a fact when its doc_id matches and one of the fact's
pages lies in that range.

* recall@k  - share of the question's facts found in the top k (each fact counted once)
* MRR       - 1 / rank of the first relevant chunk (0 when none is retrieved)
* nDCG@k    - binary gain: a chunk gains 1 when it matches a fact not matched higher up;
              DCG = sum gain_i / log2(i + 1); ideal DCG puts min(k, #facts) gains first

A question with no facts (unanswerable) is not scored by these (None); its metric is
abstention, at the end-to-end level.
"""

from __future__ import annotations

import math
import random
from typing import Any

Hit = dict[str, Any]
Fact = dict[str, Any]


def _targets(fact: Fact) -> list[tuple[str, int]]:
    pages = [int(fact["page"])] + [int(p) for p in fact.get("alt_pages") or []]
    out = [(str(fact["doc_id"]), p) for p in pages]
    for other in fact.get("also") or []:
        out.append((str(other["doc_id"]), int(other["page"])))
    return out


def is_relevant(hit: Hit, fact: Fact) -> bool:
    if hit.get("page") is None:
        return False
    low = int(hit["page"])
    high = int(hit.get("page_end") or low)
    return any(hit.get("doc_id") == doc and low <= page <= high for doc, page in _targets(fact))


def _first_new_match(hit: Hit, facts: list[Fact], matched: set[int]) -> int | None:
    for i, fact in enumerate(facts):
        if i not in matched and is_relevant(hit, fact):
            return i
    return None


def recall_at_k(hits: list[Hit], relevant: list[Fact], k: int) -> float | None:
    if not relevant:
        return None
    matched: set[int] = set()
    for hit in hits[:k]:
        i = _first_new_match(hit, relevant, matched)
        if i is not None:
            matched.add(i)
    return len(matched) / len(relevant)


def mrr(hits: list[Hit], relevant: list[Fact]) -> float | None:
    if not relevant:
        return None
    for rank, hit in enumerate(hits, start=1):
        if any(is_relevant(hit, fact) for fact in relevant):
            return 1.0 / rank
    return 0.0


def ndcg_at_k(hits: list[Hit], relevant: list[Fact], k: int) -> float | None:
    if not relevant:
        return None
    matched: set[int] = set()
    dcg = 0.0
    for position, hit in enumerate(hits[:k], start=1):
        i = _first_new_match(hit, relevant, matched)
        if i is not None:
            matched.add(i)
            dcg += 1.0 / math.log2(position + 1)
    ideal = sum(1.0 / math.log2(p + 1) for p in range(1, min(k, len(relevant)) + 1))
    return dcg / ideal


def mean(values: list[float | None]) -> float | None:
    scored = [v for v in values if v is not None]
    return sum(scored) / len(scored) if scored else None


def percentile(values: list[float], p: float) -> float:
    """Linear interpolation between closest ranks (p in 0..100)."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = (len(ordered) - 1) * p / 100
    low = int(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def typo(text: str, rng: random.Random, rate: float = 0.15) -> str:
    """Seeded keyboard noise for the noise test: each word of 4+ letters gets, with
    probability `rate`, one of: swap two adjacent letters, drop one, double one. The first
    letter is never touched, so the query stays readable."""
    words = []
    for word in text.split(" "):
        letters = [i for i, ch in enumerate(word) if ch.isalpha()]
        if len(letters) >= 4 and rng.random() < rate:
            op = rng.choice(("swap", "drop", "double"))
            i = rng.choice(letters[1:-1])
            if op == "swap" and i + 1 < len(word) and word[i + 1].isalpha():
                word = word[:i] + word[i + 1] + word[i] + word[i + 2:]
            elif op == "drop":
                word = word[:i] + word[i + 1:]
            else:
                word = word[:i] + word[i] + word[i:]
        words.append(word)
    return " ".join(words)
