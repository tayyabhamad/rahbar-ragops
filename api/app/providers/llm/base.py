"""The LLM provider interface (section 3.5). Swapping providers is one file."""

from __future__ import annotations

from typing import Any, Protocol

from ...schemas import Passage
from .common import Generation


class LLMProvider(Protocol):
    name: str

    def generate(self, question: str, passages: list[Passage],
                 older_version_requested: bool = False) -> Generation:
        """Answer the question from the passages: a `Generation` holding the validated
        `Answer` and the messages that produced it. Raise `GenerationError`
        (providers/llm/common.py) when no valid Answer could be produced; the caller
        falls back."""
        ...

    def params(self) -> dict[str, Any]:
        """Model and sampling parameters, for the trace."""
        ...
