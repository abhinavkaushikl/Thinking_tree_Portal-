"""Generation read schemas."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class GenerationRead(BaseModel):
    # from_attributes lets this be built straight from the ORM object.
    # The alias maps the ORM attribute `meta` back to the wire name `metadata`
    # — the attribute had to be renamed because Declarative reserves
    # `metadata` on the model class.
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    generation_id: uuid.UUID
    session_id: uuid.UUID
    parent_generation_id: uuid.UUID | None = None
    concept_id: uuid.UUID | None = None
    user_query: str | None = None
    full_response: str
    depth: int
    model: str | None = None
    prompt_version: str | None = None
    created_at: datetime
    meta: dict[str, Any] = Field(default_factory=dict, serialization_alias="metadata")

    @property
    def is_root(self) -> bool:
        return self.parent_generation_id is None


class GenerationSummary(BaseModel):
    """Generation without the response body.

    full_response is the largest column in the schema. Listing endpoints use
    this shape so a page of results does not carry megabytes of text.
    """

    model_config = ConfigDict(from_attributes=True)

    generation_id: uuid.UUID
    session_id: uuid.UUID
    parent_generation_id: uuid.UUID | None = None
    depth: int
    user_query: str | None = None
    created_at: datetime
