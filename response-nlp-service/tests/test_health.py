"""The service starts and answers."""

from __future__ import annotations

import pytest


async def test_app_constructs(app):
    assert app.title == "Response NLP Service"
    assert app.version == "0.1.0"


async def test_health_returns_ok(client):
    resp = await client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "response-nlp-service"
    assert "version" in body and "environment" in body


async def test_health_does_not_touch_the_database(client, monkeypatch):
    """Liveness must stay green while the database is down.

    This is the property that stops a DB blip from triggering a restart storm,
    so it is asserted rather than assumed.
    """
    import app.db.session as session_module

    async def explode() -> bool:
        raise AssertionError("liveness probe must not touch the database")

    monkeypatch.setattr(session_module, "check_database_connection", explode)
    resp = await client.get("/health")
    assert resp.status_code == 200


async def test_request_id_is_echoed(client):
    resp = await client.get("/health")
    assert resp.headers.get("X-Request-ID")


async def test_inbound_request_id_is_preserved(client):
    """A trace started upstream must survive this hop."""
    resp = await client.get("/health", headers={"X-Request-ID": "trace-abc-123"})
    assert resp.headers["X-Request-ID"] == "trace-abc-123"


async def test_openapi_schema_builds(client):
    """Catches malformed response models, which otherwise fail at first call."""
    resp = await client.get("/openapi.json")
    assert resp.status_code == 200
    assert "/health" in resp.json()["paths"]


@pytest.mark.integration
async def test_readiness_reports_database(client, db_available):
    resp = await client.get("/health/ready")
    body = resp.json()
    assert "database" in body["checks"]
    if db_available:
        assert resp.status_code == 200
        assert body["status"] == "ready"
        assert body["checks"]["database"] is True
    else:
        assert resp.status_code == 503
        assert body["status"] == "degraded"
