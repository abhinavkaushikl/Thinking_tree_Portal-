"""Shared response schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    status: Literal["ready", "degraded"]
    service: str
    checks: dict[str, bool]
    checked_at: datetime


class ErrorResponse(BaseModel):
    model_config = ConfigDict(json_schema_extra={
        "example": {"detail": "Generation not found", "request_id": "a1b2c3"}
    })

    detail: str
    request_id: str | None = Field(default=None)
