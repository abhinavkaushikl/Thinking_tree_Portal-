"""
Session store tests.

The bug these guard against: with Redis unreachable, `CacheService.set` logged a
warning and returned nothing, so POST /sessions answered 200 with an ID that was
never stored — and the very next call (the topic submit) answered 404
"Session not found". The failure looked like a client bug and hid an outage.

The dead-Redis tests use a REAL CacheService pointed at a closed port rather
than a stub: the property that matters is what happens when the actual client
fails to connect.

    pytest tests/test_session_store.py -v
"""

from __future__ import annotations

import os
import uuid

import asyncpg
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from api.app import create_app
from api.dependencies import get_cache, get_session_service
from services.auth import AuthRepository, AuthService
from services.cache_service import CacheService, redact_url
from services.session_service import SessionService, SessionStoreError
from utils.config_loader import load_config

# Port 1 is reserved and nothing listens on it: connection refused, instantly.
DEAD_REDIS_URL = "redis://127.0.0.1:1/0"


class MemoryCache:
    """In-memory stand-in for the healthy path only."""

    enabled = True

    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def set(self, key: str, value: str, ttl: int = 86400) -> bool:
        self.data[key] = value
        return True


@pytest.fixture
def dead_cache(monkeypatch: pytest.MonkeyPatch) -> CacheService:
    monkeypatch.setenv("REDIS_URL", DEAD_REDIS_URL)
    return CacheService()


@pytest.mark.parametrize(
    "url, expected",
    [
        ("redis://default:s3cr3t@example.db.redis.io:17796", "redis://example.db.redis.io:17796"),
        ("rediss://:s3cr3t@host.upstash.io:6379/0", "rediss://host.upstash.io:6379"),
        ("redis://localhost:6379/0", "redis://localhost:6379"),
    ],
)
def test_redact_url_never_leaks_the_password(url: str, expected: str):
    assert redact_url(url) == expected
    assert "s3cr3t" not in redact_url(url)


async def test_startup_log_does_not_contain_the_redis_password(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
):
    monkeypatch.setenv("REDIS_URL", "redis://default:s3cr3t@127.0.0.1:1/0")
    with caplog.at_level("DEBUG"):
        CacheService()
    # Guard against a vacuous pass: the line must actually have been captured.
    assert "Cache service initialized" in caplog.text
    assert "s3cr3t" not in caplog.text


async def test_cache_set_reports_failure_when_redis_is_down(dead_cache: CacheService):
    assert await dead_cache.set("k", "v", ttl=10) is False


async def test_create_raises_instead_of_returning_an_unstored_id(dead_cache: CacheService):
    sessions = SessionService(dead_cache)
    with pytest.raises(SessionStoreError):
        await sessions.create()


async def test_update_raises_when_the_write_is_lost(dead_cache: CacheService):
    sessions = SessionService(dead_cache)
    with pytest.raises(SessionStoreError):
        await sessions.update("some-id", {"step": "clarify"})


async def test_healthy_store_still_round_trips():
    sessions = SessionService(MemoryCache())  # type: ignore[arg-type]
    session_id, _ = await sessions.create()

    state = await sessions.get(session_id)
    assert state is not None and state["step"] == "topic"

    state["step"] = "clarify"
    await sessions.update(session_id, state)
    assert (await sessions.get(session_id))["step"] == "clarify"


async def test_unknown_session_is_still_none_not_an_error():
    sessions = SessionService(MemoryCache())  # type: ignore[arg-type]
    assert await sessions.get("never-created") is None


async def test_post_sessions_is_503_not_a_phantom_200(dead_cache: CacheService):
    app = create_app()
    app.dependency_overrides[get_session_service] = lambda: SessionService(dead_cache)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/v1/sessions")

    assert res.status_code == 503
    assert "session_id" not in res.json()
    assert "unavailable" in res.json()["detail"].lower()


# --------------------------------------------------------------- PostgreSQL
# The fallback is a property of a real database, so these run against one.
# Set TEST_POSTGRES_URL to point them elsewhere; they skip when none is
# reachable. They only ever touch rows they created themselves.


@pytest_asyncio.fixture
async def pg_pool():
    dsn = os.getenv("TEST_POSTGRES_URL") or load_config()["postgres"]["url"]
    try:
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2, timeout=3, statement_cache_size=0)
    except Exception:
        pytest.skip("PostgreSQL unavailable")
    yield pool
    async with pool.acquire() as conn:
        # Only if a test created the table; never drop anything.
        if await conn.fetchval("SELECT to_regclass('session_state') IS NOT NULL"):
            await conn.execute("DELETE FROM session_state WHERE session_id LIKE 'test-%'")
    await pool.close()


async def test_session_survives_a_dead_redis_via_postgres(dead_cache: CacheService, pg_pool):
    sessions = SessionService(dead_cache, pg_pool)

    session_id, _ = await sessions.create()
    state = await sessions.get(session_id)
    assert state is not None and state["step"] == "topic"

    state["step"] = "clarify"
    state["topic"] = "transformers"
    await sessions.update(session_id, state)

    again = await sessions.get(session_id)
    assert again["step"] == "clarify" and again["topic"] == "transformers"


async def test_another_instance_can_read_the_session(dead_cache: CacheService, pg_pool):
    """Serverless: the request that creates a session and the one that reads it
    usually land on different instances, sharing nothing but the database."""
    session_id, _ = await SessionService(dead_cache, pg_pool).create()

    other_instance = SessionService(dead_cache, pg_pool)
    state = await other_instance.get(session_id)
    assert state is not None and state["session_id"] == session_id


async def test_expired_sessions_are_not_returned(dead_cache: CacheService, pg_pool):
    sessions = SessionService(dead_cache, pg_pool)
    assert await sessions._ensure_table()
    sid = f"test-{uuid.uuid4()}"
    async with pg_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO session_state VALUES ($1, '{\"step\": \"topic\"}'::jsonb, now() - interval '1 minute')",
            sid,
        )
    assert await sessions.get(sid) is None


async def test_healthy_redis_never_touches_postgres(pg_pool):
    sessions = SessionService(MemoryCache(), pg_pool)  # type: ignore[arg-type]
    assert await sessions._ensure_table()

    session_id, _ = await sessions.create()
    async with pg_pool.acquire() as conn:
        rows = await conn.fetchval(
            "SELECT count(*) FROM session_state WHERE session_id = $1", session_id
        )
    assert rows == 0


async def test_unknown_session_is_none_with_postgres_attached(dead_cache: CacheService, pg_pool):
    assert await SessionService(dead_cache, pg_pool).get(f"test-{uuid.uuid4()}") is None


async def test_http_flow_works_with_redis_down(dead_cache: CacheService, pg_pool):
    """The exact failure from production: create a session, then use it."""
    app = create_app()
    app.dependency_overrides[get_session_service] = lambda: SessionService(dead_cache, pg_pool)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post("/api/v1/sessions")
        assert created.status_code == 200
        session_id = created.json()["session_id"]

        fetched = await client.get(f"/api/v1/sessions/{session_id}")

    assert fetched.status_code == 200
    assert fetched.json()["step"] == "topic"


# ------------------------------------------------------- CACHE_ENABLED=false


@pytest.fixture
def disabled_cache(monkeypatch: pytest.MonkeyPatch) -> CacheService:
    # REDIS_URL deliberately points at a dead port: a disabled cache must not
    # even try it.
    monkeypatch.setenv("REDIS_URL", DEAD_REDIS_URL)
    monkeypatch.setenv("CACHE_ENABLED", "false")
    return CacheService()


async def test_disabled_cache_is_inert(disabled_cache: CacheService):
    assert disabled_cache.enabled is False
    assert await disabled_cache.get("k") is None
    assert await disabled_cache.set("k", "v") is False
    assert await disabled_cache.consume("k") is False
    assert await disabled_cache.ping() is False
    with pytest.raises(Exception):
        await disabled_cache.incr("k", ttl=10)


async def test_cache_stays_on_by_default(dead_cache: CacheService):
    assert dead_cache.enabled is True


async def test_disabled_cache_stores_sessions_in_postgres(
    disabled_cache: CacheService, pg_pool, caplog: pytest.LogCaptureFixture
):
    sessions = SessionService(disabled_cache, pg_pool)
    with caplog.at_level("DEBUG"):
        session_id, _ = await sessions.create()
        state = await sessions.get(session_id)
    assert state is not None and state["step"] == "topic"
    # Postgres is the store here, not a fallback, so it must not read like a fault.
    assert "rejected" not in caplog.text


async def test_disabled_cache_without_postgres_is_a_503(disabled_cache: CacheService):
    app = create_app()
    app.dependency_overrides[get_session_service] = lambda: SessionService(disabled_cache)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.post("/api/v1/sessions")
    assert res.status_code == 503


async def test_health_is_healthy_when_the_cache_is_off_on_purpose(disabled_cache: CacheService):
    app = create_app()
    app.dependency_overrides[get_cache] = lambda: disabled_cache
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/v1/health")
    assert res.status_code == 200
    assert res.json()["status"] == "healthy"
    assert res.json()["redis"] is False


async def test_health_is_degraded_when_redis_is_broken_unintentionally(dead_cache: CacheService):
    app = create_app()
    app.dependency_overrides[get_cache] = lambda: dead_cache
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        res = await client.get("/api/v1/health")
    assert res.json()["status"] == "degraded"


# --------------------------------------------------- Google sign-in state
# Regression: with Redis down, the OAuth state was written only to the cache,
# the write failed silently, and the callback could never validate it.


@pytest_asyncio.fixture
async def auth_service_factory(pg_pool):
    async with pg_pool.acquire() as conn:
        if not await conn.fetchval("SELECT to_regclass('auth_oauth_states') IS NOT NULL"):
            pytest.skip("auth schema (db/005_auth.sql) not applied")

    def make(cache: CacheService) -> AuthService:
        return AuthService(AuthRepository(pg_pool), cache=cache)

    yield make


@pytest.mark.parametrize("which", ["dead_cache", "disabled_cache"])
async def test_google_oauth_state_survives_without_redis(
    which: str, request: pytest.FixtureRequest, auth_service_factory
):
    svc = auth_service_factory(request.getfixturevalue(which))
    state = f"test-{uuid.uuid4()}"

    await svc.create_google_oauth_state(state, expires_at_seconds=300)

    assert await svc.consume_google_oauth_state(state) is True
    # One-time: a replayed callback must be rejected.
    assert await svc.consume_google_oauth_state(state) is False


async def test_unknown_google_oauth_state_is_rejected(dead_cache: CacheService, auth_service_factory):
    svc = auth_service_factory(dead_cache)
    assert await svc.consume_google_oauth_state(f"test-{uuid.uuid4()}") is False
