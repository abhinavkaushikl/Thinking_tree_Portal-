"""Concept read schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ConceptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    concept_id: uuid.UUID
    canonical_name: str
    concept_type: str
    description: str | None = None
    created_at: datetime
    updated_at: datetime
    meta: dict[str, Any] = Field(default_factory=dict, serialization_alias="metadata")


class GenerationConceptRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    generation_id: uuid.UUID
    concept_id: uuid.UUID
    relevance_score: float | None = None
    extraction_method: str
    extraction_version: str
    start_position: int | None = None
    end_position: int | None = None
    created_at: datetime
