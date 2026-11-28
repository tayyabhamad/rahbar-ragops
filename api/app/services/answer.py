"""Turns a question into an AskResponse and one trace record: the query pipeline.

    1. validate         AskRequest (3..500 chars) did it before we got here
    2. rewrite          whitespace and campus abbreviations (rewrite.py); query rail flags
    3. embed            the rewritten query, with the same EMBED_MODEL the indexer used
    4. cache            skipped for follow-ups and for no_cache requests (the eval suite)
    5. retrieve         top_k from Chroma, status=active unless an older version is asked for
    6. rail             retrieved passages that try to instruct the model are dropped
    7. floor            best remaining similarity below RELEVANCE_FLOOR: abstain, honestly
    8. generate         the provider builds the prompt, enforces the schema, retries once
    9. validate         drop every citation that names nothing we retrieved
   10. store + trace    the cache entry when safe; one trace record, always

Every stage is timed by a StageClock; the timings, the filters, the candidates and the
exact prompt go into the trace (services/trace.py), which is what makes an answer
explainable afterwards from the trace alone (D2, D5).
"""

from __future__ import annotations

import logging
from typing import Any

from ..config import Settings
from ..logjson import request_id_var
from ..providers.llm.base import LLMProvider
from ..providers.llm.common import GenerationError
from ..retrieval.base import Retriever
from ..routes import metrics
from ..schemas import Answer, AskResponse, ContextPassage, Passage, RetrievedRef
from .cache import SemanticCache
from .guards import asks_for_older_version, is_followup
from .rails import scan_passages, scan_query
from .rewrite import rewrite_query
from .trace import StageClock, TraceWriter, build_trace, new_trace_id
from .validate import abstention_answer, fallback_answer, filter_citations

log = logging.getLogger("rahbar.answer")

_DEFAULT_TRACER = TraceWriter("", "local")


class Pipeline:
    """Holds the generation stamp between requests so cache invalidation is one compare."""

    def __init__(self) -> None:
        self.last_generation: str | None = None

    def note_generation(self, generation: str, cache: SemanticCache | None) -> None:
        if cache is not None and generation not in ("unavailable", "none") \
                and self.last_generation not in (None, generation):
            cache.invalidate_other(generation)
        if generation not in ("unavailable", "none"):
            self.last_generation = generation


_pipeline = Pipeline()


def _ref(p: Passage) -> RetrievedRef:
    return RetrievedRef(chunk_id=p.chunk_id, source=p.source, section=p.section, page=p.page,
                        score=p.score, doc_id=p.doc_id, doc_version=p.doc_version,
                        page_end=p.page_end)


def _context(p: Passage) -> ContextPassage:
    return ContextPassage(**_ref(p).model_dump(), text=p.text)


def answer_question(
    question: str,
    retriever: Retriever,
    provider: LLMProvider,
    settings: Settings,
    cache: SemanticCache | None = None,
    *,
    tracer: TraceWriter | None = None,
    no_cache: bool = False,
    return_context: bool = False,
) -> AskResponse:
    tracer = tracer or _DEFAULT_TRACER
    clock = StageClock()
    rid = request_id_var.get()
    trace_id = new_trace_id()
    followup = is_followup(question)
    older = asks_for_older_version(question)
    generation = retriever.index_generation()
    _pipeline.note_generation(generation, cache)
    use_cache = cache is not None and not followup and not no_cache
    actions: list[dict[str, Any]] = []

    # 2. Rewrite, and flag a question that itself tries to instruct the model.
    with clock.stage("rewrite"):
        rewritten = rewrite_query(question)
        actions.extend(a.as_dict() for a in scan_query(question))
    retrieval_query = rewritten or question

    # 3 + 4. Embed once; the vector serves the cache lookup and the retrieval.
    with clock.stage("embed"):
        vector = retriever.embed_question(retrieval_query)
    if use_cache and cache is not None:
        with clock.stage("cache"):
            hit = cache.lookup(vector, generation)
        if hit is not None:
            cached_response, similarity = hit
            response = AskResponse(**{**cached_response, "request_id": rid, "cached": True,
                                      "trace_id": trace_id, "contexts": None,
                                      "stages_ms": None})
            latency = clock.finish()
            if return_context:
                response.stages_ms = latency
            tracer.write(build_trace(
                trace_id=trace_id, query=question, rewritten_query=rewritten,
                release=settings.release, embed_model=settings.embed_model,
                embed_version=settings.embed_version, collection=settings.collection,
                index_generation=generation, filters={}, retrieved=[], reranked_order=[],
                context=[], older_version_requested=older,
                prompt_version=settings.prompt_version, prompt=None, model=provider.name,
                params={**provider.params(), "top_k": settings.top_k,
                        "cache_similarity": round(similarity, 4)},
                response=response.answer,
                citations=[c.model_dump() for c in response.citations],
                answered_from_context=response.answered_from_context, abstention_reason=None,
                guardrail_actions=actions, latency_ms=latency, cache="hit",
                pod=settings.pod_name))
            log.info("answered from cache", extra={"similarity": round(similarity, 4),
                                                   "generation": generation,
                                                   "trace_id": trace_id})
            return response
    elif cache is not None:
        metrics.CACHE_LOOKUPS.labels(result="skipped").inc()
    cache_state = "miss" if use_cache else "bypass"

    # 5. Retrieve.
    with clock.stage("retrieve"):
        result = retriever.retrieve_detailed(retrieval_query, settings.top_k,
                                             include_superseded=older, vector=vector)
    metrics.RETRIEVAL_LATENCY.observe(
        (clock.ms.get("embed", 0) + clock.ms.get("retrieve", 0)) / 1000)
    candidates = result.passages

    # 6. Retrieval rail: poisoned passages never reach the model.
    with clock.stage("rail"):
        kept, rail_actions = scan_passages(candidates)
        actions.extend(a.as_dict() for a in rail_actions)
    best = max((p.score for p in kept), default=0.0)
    if candidates:
        metrics.TOP1_SIMILARITY.observe(max(p.score for p in candidates))
    for action in actions:
        metrics.INJECTION_FLAGGED.labels(target=action["target"]).inc()

    # 7. Relevance floor, then 8 + 9. generate and validate.
    fallback = False
    dropped = 0
    abstain_reason: str | None = None
    messages: list[dict[str, str]] | None = None
    attempts = 0
    retry_error: str | None = None
    if not kept or best < settings.relevance_floor:
        answer = abstention_answer(f"best similarity {best:.3f} is below the floor "
                                   f"{settings.relevance_floor}")
        abstain_reason = "rail" if candidates and not kept else "floor"
    else:
        with clock.stage("generate"):
            try:
                generated = provider.generate(question, kept, older_version_requested=older)
                answer, messages = generated.answer, generated.messages
                attempts, retry_error = generated.attempts, generated.retry_error
            except GenerationError as exc:
                metrics.FALLBACKS.inc()
                fallback = True
                answer = fallback_answer(str(exc))
                log.error("generation failed twice; returning the fallback",
                          extra={"error": str(exc), "trace_id": trace_id})
        metrics.GENERATION_LATENCY.observe(clock.ms.get("generate", 0) / 1000)
        with clock.stage("validate"):
            answer, dropped, abstain_reason = _ground(answer, kept)

    if abstain_reason:
        metrics.ABSTENTIONS.labels(reason=abstain_reason).inc()

    response = AskResponse(
        request_id=rid,
        answer=answer.answer,
        citations=answer.citations,
        answered_from_context=answer.answered_from_context,
        confidence=answer.confidence,
        retrieved=[_ref(p) for p in candidates],
        provider=provider.name,
        trace_id=trace_id,
    )

    # 10. Store, only when it is safe to serve this answer to everyone.
    cacheable = (use_cache and not fallback and response.answered_from_context
                 and bool(response.citations))
    if cacheable and cache is not None:
        cache.store(question, vector, response.model_dump(exclude={"contexts", "stages_ms"}),
                    generation)

    latency = clock.finish()
    for stage, ms in latency.items():
        metrics.STAGE_LATENCY.labels(stage=stage).observe(ms / 1000)
    if return_context:
        response.contexts = [_context(p) for p in kept]
        response.stages_ms = latency
    semantic_rank = {cid: i for i, cid in enumerate(result.semantic_ids)}
    tracer.write(build_trace(
        trace_id=trace_id, query=question, rewritten_query=rewritten, release=settings.release,
        embed_model=settings.embed_model, embed_version=settings.embed_version,
        collection=settings.collection, index_generation=generation, filters=result.filters,
        retrieved=[{"chunk_id": p.chunk_id, "doc_id": p.doc_id, "doc_version": p.doc_version,
                    "page": p.page, "page_end": p.page_end, "score": p.score,
                    "semantic_rank": semantic_rank.get(p.chunk_id)} for p in candidates],
        reranked_order=[p.chunk_id for p in kept],
        context=[{"chunk_id": p.chunk_id, "source": p.source, "section": p.section,
                  "page": p.page, "doc_id": p.doc_id, "doc_version": p.doc_version,
                  "text": p.text} for p in kept] if messages is not None else [],
        older_version_requested=older, prompt_version=settings.prompt_version, prompt=messages,
        model=provider.name,
        params={**provider.params(), "top_k": settings.top_k,
                "relevance_floor": settings.relevance_floor, "attempts": attempts,
                "retry_error": retry_error, "fallback": fallback},
        response=response.answer, citations=[c.model_dump() for c in response.citations],
        answered_from_context=response.answered_from_context, abstention_reason=abstain_reason,
        guardrail_actions=actions, latency_ms=latency, cache=cache_state,
        pod=settings.pod_name))

    log.info(
        "answered",
        extra={
            "trace_id": trace_id,
            "retriever": retriever.name,
            "provider": provider.name,
            "top_k": settings.top_k,
            "chunk_ids": [p.chunk_id for p in candidates],
            "scores": [round(p.score, 4) for p in candidates],
            "best_score": round(best, 4),
            "relevance_floor": settings.relevance_floor,
            "answered_from_context": response.answered_from_context,
            "abstention_reason": abstain_reason,
            "fallback": fallback,
            "citations_dropped": dropped,
            "guardrail_actions": len(actions),
            "followup": followup,
            "older_version": older,
            "cached_write": cacheable,
            "generation": generation,
        },
    )
    return response


def _ground(answer: Answer, passages: list[Passage]) -> tuple[Answer, int, str | None]:
    """Keep only citations that name a retrieved passage; demote an uncited answer."""
    kept, dropped = filter_citations(answer.citations, passages)
    reason: str | None = None
    if answer.answered_from_context and not kept:
        reason = "no_valid_citation"
        answer = Answer(
            reasoning=answer.reasoning + " [demoted: no citation matched a retrieved passage]",
            answer=("I found related passages but could not ground an answer in them with a "
                    "valid citation, so I am not treating this as answered from the corpus. "
                    "Draft answer, unverified: " + answer.answer),
            citations=[],
            answered_from_context=False,
            confidence="low",
        )
    elif not answer.answered_from_context:
        reason = "model"
        answer = answer.model_copy(update={"citations": kept, "confidence": "low"})
    else:
        answer = answer.model_copy(update={"citations": kept})
    return answer, dropped, reason
