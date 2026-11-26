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

import redis.asyncio as redis

from services.cache_service import CacheService
from utils.config_loader import load_config
from utils.logger import get_logger

logger = get_logger(__name__)


class SessionStoreError(RuntimeError):
    """The session store (Redis) did not accept a write.

    Distinct from "session not found". Previously a failed write was swallowed
    by the cache layer, so POST /sessions returned 200 with an ID that was never
    stored, and the very next call answered 404 "Session not found" — a
    misleading symptom that pointed at the client instead of at Redis.
    """


class SessionService:
    def __init__(self, cache: CacheService) -> None:
        config = load_config()
        self._cache = cache
        self._ttl = config["redis"].get("session_ttl", 3600)

    def _key(self, session_id: str) -> str:
        return f"session:{session_id}"

    async def _write(self, session_id: str, state: dict) -> None:
        stored = await self._cache.set(
            self._key(session_id),
            json.dumps(state),
            ttl=self._ttl,
        )
        if not stored:
            logger.error("Session store rejected write for %s", session_id)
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
        await self._write(session_id, initial_state)
        logger.info("Session created: %s", session_id)
        return session_id, initial_state

    async def get(self, session_id: str) -> dict | None:
        raw = await self._cache.get(self._key(session_id))
        if raw is None:
            return None
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.error("Corrupt session data for %s", session_id)
            return None

    async def update(self, session_id: str, state: dict) -> None:
        await self._write(session_id, state)

    async def delete(self, session_id: str) -> None:
        await self._cache.set(self._key(session_id), "", ttl=1)
        logger.info("Session deleted: %s", session_id)
