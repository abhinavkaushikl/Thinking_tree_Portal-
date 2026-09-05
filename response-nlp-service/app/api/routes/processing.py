"""Concept-processing endpoints.

MANUAL / RECOVERY ONLY. Nothing calls these automatically — a generation is
processed because a human or an operational script asked for it. The automatic
event mechanism arrives in Batch 6; until then this is the whole trigger
surface, which is why it is safe for it to be synchronous.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import ConceptLinkRepo, DbSession, ProcessingRepo, ProcessingService
from app.core.logging import get_logger
from app.db.models.response_processing import ConceptStatus
from app.schemas.processing_api import (
    ConceptLinkRead,
    GenerationConceptsResponse,
    ProcessResponse,
    ProcessingStatusResponse,
)
from app.services.concept_processing_service import ProcessingOutcome

logger = get_logger(__name__)

router = APIRouter(tags=["processing"])


@router.post(
    "/process/{generation_id}",
    response_model=ProcessResponse,
    summary="Extract and persist concepts for a generation",
    responses={404: {"description": "Generation not found"},
               409: {"description": "Already being processed"}},
)
async def process_generation(
    generation_id: uuid.UUID,
    service: ProcessingService,
    force: bool = Query(
        False,
        description="Reprocess a generation that already completed. "
                    "Safe — writes are upserts — but re-runs the LLM.",
    ),
) -> ProcessResponse:
    """Run the full pipeline: NLP -> LLM validation -> persistence.

    Idempotent. Calling it twice on the same generation does not duplicate
    anything: the second call returns outcome=`already_completed` without
    re-running the LLM.
    """
    report = await service.process_generation(generation_id, force=force)

    if report.outcome == ProcessingOutcome.NOT_FOUND:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Generation {generation_id} not found",
        )

    if report.outcome == ProcessingOutcome.LOCKED:
        # 409 rather than 202: another worker holds the claim, and the caller
        # should retry later rather than assume this call scheduled anything.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Generation {generation_id} is already being processed",
        )

    return ProcessResponse(
        generation_id=report.generation_id,
        status=report.status,
        outcome=report.outcome,
        candidates_extracted=report.candidates_extracted,
        concepts_validated=report.concepts_validated,
        concepts_created=report.concepts_created,
        concepts_reused=report.concepts_reused,
        links_written=report.links_written,
        duration_ms=report.duration_ms,
        error=report.error,
    )


@router.get(
    "/processing/{generation_id}",
    response_model=ProcessingStatusResponse,
    summary="Processing status for a generation",
    responses={404: {"description": "Generation was never enqueued"}},
)
async def get_processing_status(
    generation_id: uuid.UUID,
    repo: ProcessingRepo,
) -> ProcessingStatusResponse:
    """404 here means "never enqueued", which is distinct from "pending"."""
    row = await repo.get_processing_status(generation_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No processing record for generation {generation_id}",
        )
    return ProcessingStatusResponse.model_validate(row)


@router.get(
    "/generations/{generation_id}/concepts",
    response_model=GenerationConceptsResponse,
    summary="Concepts extracted from a generation",
)
async def get_generation_concepts(
    generation_id: uuid.UUID,
    links: ConceptLinkRepo,
    processing: ProcessingRepo,
) -> GenerationConceptsResponse:
    """Returns an empty list rather than 404 when nothing was extracted.

    A generation with no concepts is a legitimate outcome, not a missing
    resource; `status` tells the caller whether that is because processing has
    not run yet.

    Redis is consulted first and is purely an accelerator: a miss, a timeout or
    a dead Redis all fall through to PostgreSQL, which is the source of truth.
    The cache is invalidated on every write, so it cannot serve a stale view
    after a reprocess.
    """
    from app.cache import get_cache

    cache = get_cache()
    state = await processing.get_processing_status(generation_id)

    cached = await cache.get_concepts(generation_id)
    if cached is not None:
        return GenerationConceptsResponse(
            generation_id=generation_id,
            status=state.concept_status if state else None,
            count=len(cached),
            concepts=[ConceptLinkRead.model_validate(c) for c in cached],
        )

    rows = await links.get_concepts_for_generation(generation_id)

    concepts = [
        ConceptLinkRead(
            concept_id=row.concept_id,
            canonical_name=row.concept.canonical_name,
            concept_type=row.concept.concept_type,
            description=row.concept.description,
            relevance_score=row.relevance_score,
            start_position=row.start_position,
            end_position=row.end_position,
            extraction_method=row.extraction_method,
            extraction_version=row.extraction_version,
        )
        for row in rows
    ]

    # Only cache a settled result. Caching mid-processing would pin an
    # incomplete concept list for the whole TTL.
    if state is not None and state.concept_status == ConceptStatus.COMPLETED.value:
        await cache.set_concepts(
            generation_id, [c.model_dump(mode="json") for c in concepts]
        )

    return GenerationConceptsResponse(
        generation_id=generation_id,
        status=state.concept_status if state else None,
        count=len(concepts),
        concepts=concepts,
    )


@router.get(
    "/events/{generation_id}",
    summary="Outbox events for a generation (operational visibility)",
)
async def get_events_for_generation(
    generation_id: uuid.UUID,
    session: DbSession,
) -> dict:
    """Shows that the event was emitted and what became of it.

    Operational only — nothing in the normal flow reads this. It exists so the
    "did the trigger fire, and did the consumer deliver it?" question has an
    answer that does not require psql.
    """
    from app.repositories.outbox import OutboxRepository

    events = await OutboxRepository(session).for_aggregate(generation_id)
    return {
        "generation_id": str(generation_id),
        "count": len(events),
        "events": [
            {
                "event_id": str(e.event_id),
                "event_type": e.event_type,
                "status": e.status,
                "attempt_count": e.attempt_count,
                "last_error": e.last_error,
                "created_at": e.created_at.isoformat(),
                "published_at": e.published_at.isoformat() if e.published_at else None,
                "payload": e.payload,
            }
            for e in events
        ],
    }
