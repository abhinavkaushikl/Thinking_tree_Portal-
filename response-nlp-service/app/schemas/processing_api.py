"""Request/response shapes for the processing endpoints."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.db.models.response_processing import ConceptStatus
from app.services.concept_processing_service import ProcessingOutcome


class ProcessResponse(BaseModel):
    """Result of POST /process/{generation_id}.

    `status` is the generation's status *after* the call. Batch 5 processes
    synchronously, so a successful call returns "completed" rather than
    "processing" — reporting "processing" for work that has already finished
    would make the field useless for deciding whether to poll.

    `outcome` carries what actually happened, which `status` alone cannot say:
    "completed" and "already_completed" both leave status="completed", but only
    one of them did work.
    """

    generation_id: uuid.UUID
    status: ConceptStatus
    outcome: ProcessingOutcome

    candidates_extracted: int = 0
    concepts_validated: int = 0
    concepts_created: int = 0
    concepts_reused: int = 0
    links_written: int = 0
    duration_ms: float = 0.0
    error: str | None = None


class ConceptLinkRead(BaseModel):
    """One concept as it appears in a specific generation."""

    model_config = ConfigDict(from_attributes=True)

    concept_id: uuid.UUID
    canonical_name: str
    concept_type: str
    description: str | None = None
    relevance_score: float | None = None
    start_position: int | None = None
    end_position: int | None = None
    extraction_method: str
    extraction_version: str


class GenerationConceptsResponse(BaseModel):
    generation_id: uuid.UUID
    status: ConceptStatus | None = Field(
        default=None,
        description="Processing status, or null if the generation was never enqueued.",
    )
    count: int
    concepts: list[ConceptLinkRead] = Field(default_factory=list)


class ProcessingStatusResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    generation_id: uuid.UUID
    concept_status: ConceptStatus
    attempt_count: int
    last_error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime
