"""Health endpoints.

Two probes, deliberately different:

  /health        liveness  — is the process up? Touches nothing external.
  /health/ready  readiness — can it serve? Pings the database.

Conflating them is a classic outage amplifier: if liveness checked the database,
a brief DB blip would make the orchestrator kill and restart every replica at
once, turning a recoverable dependency failure into a full outage. Liveness must
only answer "is this process wedged?".
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Response, status

from app.core.config import settings
from app.db.session import check_database_connection
from app.schemas.common import HealthResponse, ReadinessResponse

router = APIRouter(tags=["health"])

API_VERSION = "0.1.0"


@router.get("/health", response_model=HealthResponse, summary="Liveness probe")
async def health() -> HealthResponse:
    return HealthResponse(
        service=settings.service_name,
        version=API_VERSION,
        environment=settings.environment,
    )


@router.get(
    "/health/ready",
    response_model=ReadinessResponse,
    summary="Readiness probe",
    responses={503: {"model": ReadinessResponse, "description": "A dependency is down"}},
)
async def readiness(response: Response) -> ReadinessResponse:
    db_ok = await check_database_connection()
    checks = {"database": db_ok}

    all_ok = all(checks.values())
    if not all_ok:
        # 503 so a load balancer removes this replica from rotation rather than
        # sending it traffic it cannot serve.
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return ReadinessResponse(
        status="ready" if all_ok else "degraded",
        service=settings.service_name,
        checks=checks,
        checked_at=datetime.now(timezone.utc),
    )
