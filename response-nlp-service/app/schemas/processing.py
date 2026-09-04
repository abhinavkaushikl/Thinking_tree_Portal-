"""Processing-status schemas."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.db.models.response_processing import ConceptStatus


class ProcessingStatusRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, use_enum_values=True)

    generation_id: uuid.UUID
    concept_status: ConceptStatus
    attempt_count: int
    last_error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime
