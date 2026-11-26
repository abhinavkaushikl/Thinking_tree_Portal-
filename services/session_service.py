"""
Session Service — stores user conversation state in Redis.

WHY THIS EXISTS:
Old version: state = Python dict in RAM
  - Dies when process restarts
  - Can't share between workers
  - Can't scale horizontally

New version: state = JSON in Redis
  - Survives restarts
  - Shared across all Uvicorn workers
  - Shared across all Kubernetes pods
  - Auto-expires after TTL (no memory leaks)

HOW IT WORKS:
┌──────────┐    ┌──────────┐    ┌──────────┐
│ Worker 1 │───►│          │◄───│ Worker 3 │
│          │    │  Redis   │    │          │
│ Worker 2 │───►│ session: │◄───│ Worker 4 │
│          │    │ {state}  │    │          │
└──────────┘    └──────────┘    └──────────┘

All workers read/write the same session.
Session ID = UUID, stored as "session:{uuid}" in Redis.

FALLBACK:
Redis is the primary store. If it rejects a write (unreachable, deleted,
misconfigured) the session is written to the `session_state` table in
PostgreSQL instead, and reads check Redis first and then PostgreSQL. That keeps
the course flow working through a Redis outage rather than failing every
request. Only when BOTH stores reject the write is SessionStoreError raised.

Known limit: if Redis accepts some writes of a session and rejects a later one,
a read can return the older Redis copy. That needs Redis to flap mid-journey and
shows up as an "invalid step" error, not data loss.
"""

import json
import uuid

from services.cache_service import CacheService
from utils.config_loader import load_config
from utils.logger import get_logger

logger = get_logger(__name__)

# Created lazily on first fallback so no manual migration has to be run on the
# production database. db/007_session_state.sql holds the same statement for
# anyone who prefers to apply it by hand.
_DDL = """
CREATE TABLE IF NOT EXISTS session_state (
    session_id text        PRIMARY KEY,
    state      jsonb       NOT NULL,
    expires_at timestamptz NOT NULL
);
CREATE INDEX IF NOT EXISTS session_state_expires_idx ON session_state (expires_at);
"""


class SessionStoreError(RuntimeError):
    """No session store accepted a write.

    Distinct from "session not found". Previously a failed write was swallowed
    by the cache layer, so POST /sessions returned 200 with an ID that was never
    stored, and the very next call answered 404 "Session not found" — a
    misleading symptom that pointed at the client instead of at the store.
    """


class SessionService:
    def __init__(self, cache: CacheService, pool=None) -> None:
        config = load_config()
        self._cache = cache
        self._pool = pool  # asyncpg pool, or None when PostgreSQL is unavailable
        self._table_ready = False
        self._ttl = config["redis"].get("session_ttl", 3600)

    def _key(self, session_id: str) -> str:
        return f"session:{session_id}"

    # ------------------------------------------------------------ postgres

    async def _ensure_table(self) -> bool:
        if self._pool is None:
            return False
        if self._table_ready:
            return True
        try:
            async with self._pool.acquire() as conn:
                try:
                    await conn.execute(_DDL)
                except Exception:
                    # Two cold instances can race on first use; that is fine as
                    # long as the table now exists.
                    exists = await conn.fetchval(
                        "SELECT to_regclass('session_state') IS NOT NULL"
                    )
                    if not exists:
                        raise
            self._table_ready = True
            return True
        except Exception as exc:
            logger.warning("session_state table unavailable: %s", exc)
            return False

    async def _pg_write(self, session_id: str, state: dict, purge: bool = False) -> bool:
        if not await self._ensure_table():
            return False
        try:
            async with self._pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO session_state (session_id, state, expires_at)
                    VALUES ($1, $2::jsonb, now() + make_interval(secs => $3))
                    ON CONFLICT (session_id) DO UPDATE
                        SET state = EXCLUDED.state, expires_at = EXCLUDED.expires_at
                    """,
                    session_id,
                    json.dumps(state),
                    float(self._ttl),
                )
                if purge:
                    # Expired rows are invisible to reads; sweep them on create
                    # so the table cannot grow without bound.
                    await conn.execute("DELETE FROM session_state WHERE expires_at < now()")
            return True
        except Exception as exc:
            logger.warning("PostgreSQL session write failed for %s: %s", session_id, exc)
            return False

    async def _pg_read(self, session_id: str) -> dict | None:
        if not await self._ensure_table():
            return None
        try:
            async with self._pool.acquire() as conn:
                raw = await conn.fetchval(
                    "SELECT state::text FROM session_state "
                    "WHERE session_id = $1 AND expires_at > now()",
                    session_id,
                )
            return json.loads(raw) if raw is not None else None
        except Exception as exc:
            logger.warning("PostgreSQL session read failed for %s: %s", session_id, exc)
            return None

    async def _pg_delete(self, session_id: str) -> None:
        if not await self._ensure_table():
            return
        try:
            async with self._pool.acquire() as conn:
                await conn.execute(
                    "DELETE FROM session_state WHERE session_id = $1", session_id
                )
        except Exception as exc:
            logger.warning("PostgreSQL session delete failed for %s: %s", session_id, exc)

    # ---------------------------------------------------------------- core

    async def _write(self, session_id: str, state: dict, purge: bool = False) -> None:
        if self._cache.enabled:
            stored = await self._cache.set(
                self._key(session_id),
                json.dumps(state),
                ttl=self._ttl,
            )
            if stored:
                return
            if await self._pg_write(session_id, state, purge=purge):
                logger.warning(
                    "Redis rejected session %s; persisted to PostgreSQL fallback",
                    session_id,
                )
                return
        elif await self._pg_write(session_id, state, purge=purge):
            # Cache switched off on purpose: PostgreSQL is the store, not a fallback.
            return
        logger.error("No session store accepted the write for %s", session_id)
        raise SessionStoreError(f"could not persist session {session_id}")

    async def create(self) -> tuple[str, dict]:
        session_id = str(uuid.uuid4())
        initial_state = {
            "session_id": session_id,
            "step": "topic",
            "topic": "",
            "clarification_questions": "",
            "clarification_answers": "",
            "level": "",
            "context": "",
            "course_output": "",
            "error": "",
        }
        await self._write(session_id, initial_state, purge=True)
        logger.info("Session created: %s", session_id)
        return session_id, initial_state

    async def get(self, session_id: str) -> dict | None:
        raw = await self._cache.get(self._key(session_id))
        if raw is not None:
            try:
                return json.loads(raw)
            except json.JSONDecodeError:
                logger.error("Corrupt session data for %s", session_id)
                return None
        # Redis miss OR Redis down (the cache layer cannot tell them apart).
        return await self._pg_read(session_id)

    async def update(self, session_id: str, state: dict) -> None:
        await self._write(session_id, state)

    async def delete(self, session_id: str) -> None:
        await self._cache.set(self._key(session_id), "", ttl=1)
        await self._pg_delete(session_id)
        logger.info("Session deleted: %s", session_id)
