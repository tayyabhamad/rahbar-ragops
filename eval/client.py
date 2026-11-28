"""A small client for the release under test (the api or api-candidate Service)."""

from __future__ import annotations

import time
from typing import Any

import httpx


class RagClient:
    def __init__(self, base_url: str, timeout: float = 180.0,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.http = httpx.Client(base_url=self.base_url, timeout=timeout, transport=transport)

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = self.http.post(path, json=body)
        response.raise_for_status()
        return response.json()

    def info(self) -> dict[str, Any]:
        response = self.http.get("/api/info")
        response.raise_for_status()
        return response.json()

    def ask(self, question: str) -> tuple[dict[str, Any], float]:
        """The answer, measured as a student would wait for it (client side), with the
        cache bypassed and the context returned for the judge."""
        started = time.perf_counter()
        body = self._post("/api/ask", {"question": question, "no_cache": True,
                                       "return_context": True})
        return body, time.perf_counter() - started

    def retrieve(self, question: str, k: int = 5, include_text: bool = False) -> dict[str, Any]:
        return self._post("/api/retrieve", {"question": question, "k": k,
                                            "include_text": include_text})

    def embed(self, texts: list[str]) -> dict[str, Any]:
        return self._post("/api/embed", {"texts": texts})
