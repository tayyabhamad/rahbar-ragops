"""Retrieval metrics against hand-worked examples (Part B, component level)."""

from __future__ import annotations

import math
import random

import httpx
import pytest

from client import RagClient
from metrics import cosine, is_relevant, mrr, ndcg_at_k, percentile, recall_at_k, typo

HITS = [{"doc_id": "x", "page": 1}, {"doc_id": "a", "page": 3, "page_end": 4},
        {"doc_id": "b", "page": 7}]
REL = [{"doc_id": "a", "page": 4}, {"doc_id": "b", "page": 7}]


def test_recall_at_k() -> None:
    assert recall_at_k(HITS, REL, 1) == 0.0
    assert recall_at_k(HITS, REL, 2) == 0.5
    assert recall_at_k(HITS, REL, 3) == 1.0


def test_mrr_is_reciprocal_rank_of_first_relevant_hit() -> None:
    assert mrr(HITS, REL) == 0.5
    assert mrr([{"doc_id": "z", "page": 1}], REL) == 0.0


def test_ndcg_at_5_by_hand() -> None:
    expected = (1 / math.log2(3) + 1 / math.log2(4)) / (1 + 1 / math.log2(3))
    assert abs(ndcg_at_k(HITS, REL, 5) - expected) < 1e-9
    assert ndcg_at_k(list(reversed(HITS))[:2], REL, 5) == pytest.approx(1.0)  # b then a


def test_a_relevant_item_counts_once_even_if_two_hits_match() -> None:
    hits = [{"doc_id": "a", "page": 4}, {"doc_id": "a", "page": 4}]
    rel = [{"doc_id": "a", "page": 4}]
    assert recall_at_k(hits, rel, 5) == 1.0
    assert ndcg_at_k(hits, rel, 5) == pytest.approx(1.0)


def test_alt_pages_and_also_count_as_the_same_fact() -> None:
    rel = {"doc_id": "academic-rules", "page": 10, "alt_pages": [11],
           "also": [{"doc_id": "prospectus-academic-rules", "page": 1}]}
    assert is_relevant({"doc_id": "academic-rules", "page": 11}, rel)
    assert is_relevant({"doc_id": "prospectus-academic-rules", "page": 1, "page_end": 2}, rel)
    assert not is_relevant({"doc_id": "academic-rules", "page": 12}, rel)
    assert not is_relevant({"doc_id": "prospectus-academic-rules", "page": 3}, rel)


def test_empty_relevant_list_is_not_scored() -> None:
    assert recall_at_k(HITS, [], 5) is None
    assert mrr(HITS, []) is None and ndcg_at_k(HITS, [], 5) is None


def test_percentile_linear_interpolation() -> None:
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([10.0], 95) == 10.0
    assert percentile([100, 200, 300, 400, 500], 95) == pytest.approx(480.0)


def test_cosine() -> None:
    assert cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0


def test_typo_is_seeded_and_changes_text() -> None:
    text = "What attendance is required in lectures and laboratories this semester?"
    a = typo(text, random.Random(42), rate=0.5)
    b = typo(text, random.Random(42), rate=0.5)
    assert a == b and a != text
    assert typo(text, random.Random(42), rate=0.0) == text
    assert a.split()[0][0] == "W"                     # first letters are never touched


def test_client_sends_no_cache_and_return_context() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json
        seen.append({"path": request.url.path, "body": json.loads(request.content or b"{}")})
        return httpx.Response(200, json={"ok": True})

    client = RagClient("http://api:8000", transport=httpx.MockTransport(handler))
    body, seconds = client.ask("q?")
    client.retrieve("q?", k=5, include_text=True)
    client.embed(["a"])

    assert body == {"ok": True} and seconds >= 0
    assert seen[0] == {"path": "/api/ask", "body": {"question": "q?", "no_cache": True,
                                                    "return_context": True}}
    assert seen[1]["body"] == {"question": "q?", "k": 5, "include_text": True}
    assert seen[2] == {"path": "/api/embed", "body": {"texts": ["a"]}}
