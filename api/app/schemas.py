"""The contracts. Change them only with your partner's review: the UI, the
evaluation script and your tests all depend on these shapes.

`Answer` is what the model must produce (section 3.4). `AskResponse` is what
the API returns to the UI and to eval/run_eval.py. The model's `reasoning` is
never sent to the user.

One additive change to the starter contract: `AskResponse.cached` (default
false) tells the UI and the eval script that a response came from the semantic
cache. ADR 0003 records it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AskRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    # A3, for the offline suite: measure the pipeline rather than the cache, and return the
    # passages and stage latencies the judge and the report need.
    no_cache: bool = False
    return_context: bool = False


class Passage(BaseModel):
    """One retrieved chunk, as the retriever hands it to the generator."""

    chunk_id: str
    text: str
    source: str
    section: str
    page: int | None = None
    score: float = Field(description="Similarity, higher is closer (1 - cosine distance).")
    doc_id: str = ""
    doc_version: str = ""
    page_end: int | None = None


class Citation(BaseModel):
    source: str
    section: str
    page: int | None = None


class Answer(BaseModel):
    """The model's output contract. Send its JSON schema to the model, then validate."""

    reasoning: str
    answer: str
    citations: list[Citation]
    answered_from_context: bool
    confidence: Literal["high", "medium", "low"]


class RetrievedRef(BaseModel):
    """What the response says was retrieved. The eval suite scores against this."""

    chunk_id: str
    source: str
    section: str
    page: int | None = None
    score: float
    doc_id: str = ""
    doc_version: str = ""
    page_end: int | None = None


class ContextPassage(RetrievedRef):
    """A retrieved passage with its text: what the model actually saw."""

    text: str


class AskResponse(BaseModel):
    request_id: str
    answer: str
    citations: list[Citation]
    answered_from_context: bool
    confidence: Literal["high", "medium", "low"]
    retrieved: list[RetrievedRef]
    provider: str
    cached: bool = False
    trace_id: str = ""
    contexts: list[ContextPassage] | None = None
    stages_ms: dict[str, float] | None = None


class RetrieveRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)
    k: int = Field(default=5, ge=1, le=20)
    include_text: bool = False


class RetrieveResponse(BaseModel):
    retrieved: list[ContextPassage | RetrievedRef]
    filters: dict[str, object]
    latency_ms: float


class EmbedRequest(BaseModel):
    texts: list[str] = Field(min_length=1, max_length=64)


class EmbedResponse(BaseModel):
    vectors: list[list[float]]
    model: str
    embed_version: str
    dimension: int
    elapsed_ms: float


class InfoResponse(BaseModel):
    release: str
    collection: str
    embed_model: str
    embed_version: str
    index_generation: str
    llm_model: str
    prompt_version: str
