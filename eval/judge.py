"""The faithfulness judge (Part B, end-to-end level): is the answer supported by the context?

An LLM reads the passages the pipeline retrieved and the answer it gave, and returns
`{"supported": bool, "unsupported_claims": [...]}`. Temperature 0 and a fixed seed make it
as repeatable as the provider allows; the group labels at least 8 verdicts by hand
(eval/label.py) and the report states how often the judge agrees with them.

The judge is deliberately a different model from the generator, so the pipeline's model
is not grading its own work. It runs against any OpenAI-compatible endpoint (OpenRouter by
default) with the key from LLM_API_KEY.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any

import httpx

SYSTEM = """You are a strict grader of a question-answering system.
You receive CONTEXT passages and an ANSWER. Decide whether every factual claim in the
ANSWER is supported by the CONTEXT. Use only the CONTEXT: do not use outside knowledge,
and do not judge whether the answer is helpful or complete, only whether what it states
is supported. A claim that the documents do not cover something is supported when the
CONTEXT indeed does not cover it.
Reply with a JSON object only:
{"supported": true or false, "unsupported_claims": ["each claim that the context does not support"]}"""

USER = """QUESTION: {question}

CONTEXT:
{context}

ANSWER: {answer}"""


class Judge:
    def __init__(self, base_url: str, api_key: str, model: str, seed: int = 42,
                 timeout: float = 90.0, transport: httpx.BaseTransport | None = None) -> None:
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.model = model
        self.seed = seed
        self.http = httpx.Client(timeout=timeout, transport=transport,
                                 headers={"Authorization": f"Bearer {api_key}"})

    def _call(self, messages: list[dict[str, str]]) -> str:
        body = {"model": self.model, "messages": messages, "temperature": 0, "seed": self.seed,
                "response_format": {"type": "json_object"}}
        for attempt in range(1, 5):
            try:
                response = self.http.post(self.url, json=body)
            except httpx.TransportError:      # a timeout or dropped connection: retry
                if attempt == 4:
                    raise
                time.sleep(min(2.0 * 2 ** attempt, 30.0))
                continue
            if (response.status_code == 429 or response.status_code >= 500) and attempt < 4:
                time.sleep(min(2.0 * 2 ** attempt, 30.0))
                continue
            response.raise_for_status()
            choices = response.json().get("choices") or [{}]
            return str((choices[0].get("message") or {}).get("content") or "")
        raise RuntimeError("judge unavailable")

    @staticmethod
    def _parse(text: str) -> dict[str, Any] | None:
        found = re.search(r"\{.*\}", text, re.S)
        if not found:
            return None
        try:
            data = json.loads(found.group(0))
        except json.JSONDecodeError:
            return None
        if not isinstance(data, dict) or not isinstance(data.get("supported"), bool):
            return None
        return data

    def verdict(self, question: str, answer: str, contexts: list[str]) -> dict[str, Any]:
        context = "\n\n".join(f"[{i}] {c}" for i, c in enumerate(contexts, start=1)) or "(none)"
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": USER.format(question=question, context=context,
                                                            answer=answer)}]
        raw = ""
        for _ in range(2):
            raw = self._call(messages)
            data = self._parse(raw)
            if data is not None:
                claims = data.get("unsupported_claims") or []
                return {"supported": data["supported"],
                        "unsupported_claims": [str(c) for c in claims], "raw": raw}
        return {"supported": None, "unsupported_claims": [], "raw": raw,
                "error": "judge reply was not the expected JSON"}
