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

import pytest
from httpx import ASGITransport, AsyncClient

from api.app import create_app
from api.dependencies import get_session_service
from services.cache_service import CacheService, redact_url
from services.session_service import SessionService, SessionStoreError

# Port 1 is reserved and nothing listens on it: connection refused, instantly.
DEAD_REDIS_URL = "redis://127.0.0.1:1/0"


class MemoryCache:
    """In-memory stand-in for the healthy path only."""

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
