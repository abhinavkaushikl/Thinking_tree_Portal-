"""Shared fixtures.

Integration tests skip rather than fail when PostgreSQL is unreachable, so the
suite stays runnable on a laptop with nothing running while still proving real
connectivity in CI.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncGenerator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import SessionFactory, engine
from app.main import create_app


@pytest.fixture(autouse=True)
async def _dispose_engine_between_tests():
    """Return every pooled connection before the test's event loop closes.

    asyncpg connections are bound to the loop that opened them, and
    pytest-asyncio gives each test a fresh loop. Without this, test 2 checks out
    a connection created in test 1's now-closed loop and fails with
    "Event loop is closed" — which surfaces as a misleading "database
    unreachable". Disposing while the owning loop is still alive closes each
    connection on its own loop.

    This is a test-harness concern only: a running server has one loop for the
    lifetime of the process, which is exactly what the pool assumes.
    """
    yield
    await engine.dispose()


async def _database_available() -> bool:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def app():
    return create_app()


@pytest.fixture
async def client(app) -> AsyncGenerator[AsyncClient, None]:
    """HTTP client speaking to the app in-process.

    ASGITransport dispatches straight into the application, so no port is bound
    and the tests cannot flake on one being taken.
    """
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac


@pytest.fixture
async def db_available() -> bool:
    return await _database_available()


@pytest.fixture
async def session() -> AsyncGenerator[AsyncSession, None]:
    """A session whose work is always rolled back.

    Every test runs inside a transaction that is discarded at teardown, so tests
    cannot see each other's rows and the database ends as it started.
    """
    if not await _database_available():
        pytest.skip("PostgreSQL not reachable")

    async with SessionFactory() as s:
        await s.begin()
        try:
            yield s
        finally:
            await s.rollback()
            await s.close()


@pytest.fixture
def sample_generation_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def sample_session_id() -> uuid.UUID:
    return uuid.uuid4()
