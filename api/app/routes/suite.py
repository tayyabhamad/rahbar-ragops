"""Read-only endpoints for the offline suite (Part B) and for release identity.

* POST /api/retrieve  component level: the passages the pipeline would retrieve (query
                      rewrite + retriever, the same call /api/ask makes), no LLM.
* POST /api/embed     module level: vectors from this release's embedder, with the
                      server-side time, so embedding latency excludes HTTP overhead.
* GET  /api/info      which release, collection and embedding version this pod serves.

They run against whichever Service the eval Job points at (api or api-candidate), so the
suite always measures the release under test. Nothing here writes anything.
"""

from __future__ import annotations

import time

from fastapi import APIRouter, Request

from ..schemas import (ContextPassage, EmbedRequest, EmbedResponse, InfoResponse,
                       RetrievedRef, RetrieveRequest, RetrieveResponse)
from ..services.guards import asks_for_older_version
from ..services.rewrite import rewrite_query

router = APIRouter(prefix="/api")


@router.post("/retrieve", response_model=RetrieveResponse)
def retrieve(body: RetrieveRequest, request: Request) -> RetrieveResponse:
    state = request.app.state
    started = time.perf_counter()
    query = rewrite_query(body.question) or body.question
    result = state.retriever.retrieve_detailed(
        query, body.k, include_superseded=asks_for_older_version(body.question))
    refs: list[ContextPassage | RetrievedRef] = []
    for p in result.passages:
        ref = RetrievedRef(chunk_id=p.chunk_id, source=p.source, section=p.section,
                           page=p.page, score=p.score, doc_id=p.doc_id,
                           doc_version=p.doc_version, page_end=p.page_end)
        refs.append(ContextPassage(**ref.model_dump(), text=p.text) if body.include_text
                    else ref)
    return RetrieveResponse(retrieved=refs, filters=result.filters,
                            latency_ms=round((time.perf_counter() - started) * 1000, 2))


@router.post("/embed", response_model=EmbedResponse)
def embed(body: EmbedRequest, request: Request) -> EmbedResponse:
    state = request.app.state
    started = time.perf_counter()
    vectors = state.embedder.embed(body.texts)
    elapsed = (time.perf_counter() - started) * 1000
    return EmbedResponse(vectors=vectors, model=state.settings.embed_model,
                         embed_version=state.settings.embed_version,
                         dimension=len(vectors[0]) if vectors else 0,
                         elapsed_ms=round(elapsed, 3))


@router.get("/info", response_model=InfoResponse)
def info(request: Request) -> InfoResponse:
    s = request.app.state.settings
    return InfoResponse(release=s.release, collection=s.collection, embed_model=s.embed_model,
                        embed_version=s.embed_version,
                        index_generation=request.app.state.retriever.index_generation(),
                        llm_model=s.llm_model if s.llm_provider != "stub" else "stub",
                        prompt_version=s.prompt_version)
