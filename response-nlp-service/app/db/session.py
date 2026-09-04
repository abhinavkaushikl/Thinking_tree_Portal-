"""Async engine, session factory, and the FastAPI session dependency."""

from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

engine: AsyncEngine = create_async_engine(
    str(settings.database_url),
    echo=settings.db_echo,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=settings.db_pool_timeout,
    pool_recycle=settings.db_pool_recycle,
    # Costs one round-trip per checkout, and removes the entire class of
    # "server closed the connection unexpectedly" errors after a DB restart
    # or a network blip. Worth it for a service that must stay up.
    pool_pre_ping=True,
    connect_args={"timeout": settings.db_connect_timeout},
)

SessionFactory = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,  # attributes stay readable after commit
    autoflush=False,         # flush is explicit; no surprise writes mid-read
)


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency yielding a session scoped to one request.

    The transaction boundary is the request. A handler that raises gets a
    rollback and nothing is half-written; a handler that returns normally
    commits once. Handlers therefore never call commit() themselves, which is
    what stops a partially-applied write from escaping on the error path.
    """
    async with SessionFactory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def check_database_connection() -> bool:
    """Cheap liveness probe against the database. Never raises."""
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:  # noqa: BLE001 - probe must not propagate
        logger.warning("database health check failed", extra={"error": str(exc)})
        return False


async def dispose_engine() -> None:
    """Close the pool. Called from the lifespan shutdown hook."""
    await engine.dispose()
    logger.info("database engine disposed")
