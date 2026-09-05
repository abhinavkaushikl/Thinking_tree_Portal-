"""Event payloads."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class ResponseCreatedEvent(BaseModel):
    """Emitted for every generation, at every depth.

    Carries identifiers only — never the response text. The consumer loads the
    body from PostgreSQL, so the event stays small, cannot go stale relative to
    the row, and does not become a second copy of the source of truth.

    ``parent_generation_id`` is present for completeness but is NOT used to
    decide anything. A consumer that branched on it would be treating roots
    differently from children, which is exactly the bug this design forbids.
    """

    model_config = ConfigDict(extra="ignore")

    event_type: Literal["response.created"] = "response.created"
    event_id: uuid.UUID
    generation_id: uuid.UUID
    session_id: uuid.UUID
    parent_generation_id: uuid.UUID | None = None

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ResponseCreatedEvent:
        return cls.model_validate(payload)


class EventEnvelope(BaseModel):
    """An outbox row as the consumer sees it."""

    event_id: uuid.UUID
    event_type: str
    aggregate_id: uuid.UUID
    payload: dict[str, Any] = Field(default_factory=dict)
    attempt_count: int = 0
