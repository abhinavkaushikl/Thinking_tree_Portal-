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
"""

import json
import uuid

import asyncpg
import redis.asyncio as redis

from services.cache_service import CacheService
from utils.config_loader import load_config
from utils.logger import get_logger

logger = get_logger(__name__)


class SessionService:
    def __init__(self, cache: CacheService, pool: asyncpg.Pool | None = None) -> None:
        config = load_config()
        self._cache = cache
        self._pool = pool
        self._ttl = config["redis"].get("session_ttl", 3600)

    def _key(self, session_id: str) -> str:
        return f"session:{session_id}"

    async def create(self, owner_id: str | None = None) -> tuple[str, dict]:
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
            "owner_id": owner_id,
        }
        await self._cache.set(
            self._key(session_id),
            json.dumps(initial_state),
            ttl=self._ttl,
        )
        logger.info("Session created: %s", session_id)
        return session_id, initial_state

    async def get(self, session_id: str) -> dict | None:
        raw = await self._cache.get(self._key(session_id))
        if raw is None:
            return await self._recover(session_id)
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.error("Corrupt session data for %s", session_id)
            return None

    async def _recover(self, session_id: str) -> dict | None:
        if self._pool is None:
            return None
        try:
            async with self._pool.acquire() as conn:
                row = await conn.fetchrow(
                    """
                    SELECT s.session_id, s.owner_id, s.title,
                           g.generation_id, g.response_text, g.metadata
                    FROM sessions s
                    LEFT JOIN LATERAL (
                        SELECT generation_id, response_text, metadata
                        FROM generations
                        WHERE session_id = s.session_id
                        ORDER BY created_at DESC
                        LIMIT 1
                    ) g ON TRUE
                    WHERE s.session_id = $1
                    """,
                    uuid.UUID(session_id),
                )
            if row is None or row["generation_id"] is None:
                return None
            metadata = row["metadata"] or {}
            state = {
                "session_id": session_id,
                "owner_id": str(row["owner_id"]) if row["owner_id"] else None,
                "step": metadata.get("step", "course"),
                "topic": row["title"] or "",
                "clarification_questions": "",
                "clarification_answers": "",
                "level": metadata.get("level", ""),
                "context": "",
                "course_output": row["response_text"] or "",
                "current_generation_id": str(row["generation_id"]),
                "error": "",
                "pending_terms": [],
            }
            await self._cache.set(self._key(session_id), json.dumps(state), ttl=self._ttl)
            logger.info("Recovered session %s from PostgreSQL", session_id)
            return state
        except Exception as exc:
            logger.warning("Could not recover session %s: %s", session_id, exc)
            return None

    async def update(self, session_id: str, state: dict) -> None:
        await self._cache.set(
            self._key(session_id),
            json.dumps(state),
            ttl=self._ttl,
        )

    async def delete(self, session_id: str) -> None:
        await self._cache.set(self._key(session_id), "", ttl=1)
        logger.info("Session deleted: %s", session_id)
