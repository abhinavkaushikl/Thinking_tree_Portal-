"""Event handlers.

A handler turns one event into one call on a service. It contains no routing,
no retry logic and no transaction management — those belong to the consumer —
so a handler stays trivially testable on its own.
"""

from __future__ import annotations

import uuid
from typing import Any, Protocol

from app.core.logging import get_logger
from app.schemas.events import ResponseCreatedEvent
from app.services.concept_processing_service import (
    ConceptProcessingService,
    ProcessingOutcome,
    ProcessingReport,
)

logger = get_logger(__name__)

RESPONSE_CREATED = "response.created"


class EventHandler(Protocol):
    async def __call__(self, payload: dict[str, Any]) -> Any: ...


class ResponseCreatedHandler:
    """Runs concept processing for a newly created generation.

    THE CRITICAL RULE, made concrete: this handler reads `generation_id` and
    nothing else that affects behaviour. It never inspects
    `parent_generation_id`, never asks how deep the generation is, and has no
    branch for roots. A root, a child and a grandchild take byte-for-byte the
    same path through this code, because the only thing that distinguishes them
    is a field it does not read.
    """

    event_type = RESPONSE_CREATED

    def __init__(self, processing: ConceptProcessingService) -> None:
        self.processing = processing

    async def __call__(self, payload: dict[str, Any]) -> ProcessingReport:
        event = ResponseCreatedEvent.from_payload(payload)
        return await self.handle(event)

    async def handle(self, event: ResponseCreatedEvent) -> ProcessingReport:
        generation_id: uuid.UUID = event.generation_id

        # event_id and session_id are passed for OBSERVABILITY only — they end
        # up in the structured log line. Neither influences what is processed;
        # see the class docstring on why nothing here may branch on lineage.
        report = await self.processing.process_generation(
            generation_id,
            event_id=event.event_id,
            session_id=event.session_id,
        )

        if report.outcome == ProcessingOutcome.FAILED:
            # Raised so the consumer marks the event for retry. Processing has
            # already recorded its own failure on response_processing; this
            # makes the *delivery* retryable too.
            raise RuntimeError(
                f"Concept processing failed for {generation_id}: {report.error}"
            )

        if report.outcome == ProcessingOutcome.NOT_FOUND:
            # Not retryable. The generation was deleted between the event being
            # written and delivered — a real, ordinary race, not an error.
            # Retrying would fail identically forever.
            logger.warning(
                "generation gone before processing",
                extra={"generation_id": str(generation_id)},
            )
            return report

        logger.info(
            "handled response.created",
            extra={
                "generation_id": str(generation_id),
                "outcome": report.outcome.value,
                "links_written": report.links_written,
            },
        )
        return report


def build_handlers(processing: ConceptProcessingService) -> dict[str, EventHandler]:
    """The routing table, keyed by event_type."""
    return {RESPONSE_CREATED: ResponseCreatedHandler(processing)}
