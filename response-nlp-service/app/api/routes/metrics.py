"""Prometheus scrape endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Response

from app.core.metrics import registry

router = APIRouter(tags=["observability"])

# The exposition format Prometheus expects. `version=0.0.4` matters: without
# it some scrapers fall back to a protobuf negotiation that this endpoint does
# not implement.
CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8"


@router.get(
    "/metrics",
    summary="Prometheus metrics",
    response_class=Response,
    responses={200: {"content": {"text/plain": {}}}},
)
async def metrics() -> Response:
    return Response(content=registry.render(), media_type=CONTENT_TYPE)
