"""Durable, structured learning memory for authenticated users.

Redis remains the active workflow/cache. This service stores only durable
learning signals in PostgreSQL and deliberately fails open for the learner.
"""

from __future__ import annotations

import json
import re
import uuid
from typing import Iterable

import asyncpg

from services.mastery_service import next_mastery, status_for
from utils.logger import get_logger

logger = get_logger(__name__)


def normalize_concept(value: str) -> str:
    value = value.replace("–", "-").replace("—", "-")
    value = re.sub(r"\s+", " ", value.strip().lower())
    value = re.sub(r"\s*-\s*", "-", value)
    return value.replace(" ", "-")


class LearningMemoryService:
    def __init__(self, pool: asyncpg.Pool | None) -> None:
        self._pool = pool

    @property
    def available(self) -> bool:
        return self._pool is not None

    async def record_generation(
        self,
        *,
        owner_id: str,
        session_id: str,
        generation_id: str,
        topic: str,
        query: str,
        terms: Iterable[str],
        event_type: str,
    ) -> None:
        if self._pool is None:
            return
        names = {normalize_concept(term) for term in terms if term and normalize_concept(term)}
        try:
            async with self._pool.acquire() as conn:
                async with conn.transaction():
                    for name in names:
                        concept_id = await conn.fetchval(
                            """
                            INSERT INTO concepts (name)
                            VALUES ($1)
                            ON CONFLICT (name_key) DO UPDATE SET updated_at = now()
                            RETURNING concept_id
                            """,
                            name,
                        )
                        await conn.execute(
                            """
                            INSERT INTO generation_concepts
                                (generation_id, concept_id, extraction_method, extraction_version)
                            VALUES ($1, $2, 'term_parser', '1')
                            ON CONFLICT (generation_id, concept_id) DO NOTHING
                            """,
                            uuid.UUID(generation_id), concept_id,
                        )
                        previous = await conn.fetchrow(
                            """
                            SELECT mastery_score, exposure_count, last_seen_at
                            FROM user_concepts WHERE owner_id = $1 AND concept_id = $2
                            """,
                            uuid.UUID(owner_id), concept_id,
                        )
                        revisit = previous is not None
                        mastery = next_mastery(
                            float(previous["mastery_score"]) if previous else 0.0,
                            exposure=True,
                            revisit=revisit,
                            exploration=event_type == "DRILL_DOWN",
                        )
                        await conn.execute(
                            """
                            INSERT INTO user_concepts
                                (owner_id, concept_id, exposure_count, view_count,
                                 revisit_count, mastery_score, confidence_score, status)
                            VALUES ($1, $2, 1, 1, $3, $4, $4, $5)
                            ON CONFLICT (owner_id, concept_id) DO UPDATE SET
                                exposure_count = user_concepts.exposure_count + 1,
                                view_count = user_concepts.view_count + 1,
                                revisit_count = user_concepts.revisit_count + $3,
                                mastery_score = $4,
                                confidence_score = $4,
                                status = $5,
                                last_seen_at = now(),
                                updated_at = now()
                            """,
                            uuid.UUID(owner_id), concept_id, int(revisit), mastery, status_for(mastery),
                        )
                        await conn.execute(
                            """
                            INSERT INTO learning_events
                                (owner_id, learning_session_id, event_type, topic, concept_id, query)
                            VALUES ($1, $2, $3, $4, $5, $6)
                            """,
                            uuid.UUID(owner_id), uuid.UUID(session_id), event_type, topic,
                            concept_id, (query or "")[:10000] or None,
                        )
        except Exception as exc:
            logger.warning("Learning memory update failed: %s: %s", type(exc).__name__, exc)

    async def summary(self, owner_id: str) -> dict:
        if self._pool is None:
            return {"recent": [], "needs_review": [], "session_count": 0}
        try:
            async with self._pool.acquire() as conn:
                recent = await conn.fetch(
                    """
                    SELECT c.name, uc.status, uc.mastery_score, uc.last_seen_at
                    FROM user_concepts uc JOIN concepts c USING (concept_id)
                    WHERE uc.owner_id = $1 ORDER BY uc.last_seen_at DESC LIMIT 12
                    """, uuid.UUID(owner_id),
                )
                review = await conn.fetch(
                    """
                    SELECT c.name, uc.status, uc.mastery_score, uc.last_seen_at
                    FROM user_concepts uc JOIN concepts c USING (concept_id)
                    WHERE uc.owner_id = $1 AND uc.mastery_score < 0.5
                    ORDER BY uc.last_seen_at ASC LIMIT 8
                    """, uuid.UUID(owner_id),
                )
                count = await conn.fetchval(
                    "SELECT count(*) FROM sessions WHERE owner_id = $1", uuid.UUID(owner_id)
                )
            return {
                "recent": [dict(row) for row in recent],
                "needs_review": [dict(row) for row in review],
                "session_count": int(count or 0),
            }
        except Exception as exc:
            logger.warning("Learning summary unavailable: %s: %s", type(exc).__name__, exc)
            return {"recent": [], "needs_review": [], "session_count": 0}

    async def history(self, owner_id: str) -> list[dict]:
        if self._pool is None:
            return []
        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT s.session_id, s.title, s.status, s.created_at, s.updated_at,
                           count(g.generation_id)::int AS generation_count
                    FROM sessions s LEFT JOIN generations g USING (session_id)
                    WHERE s.owner_id = $1
                    GROUP BY s.session_id
                    ORDER BY s.updated_at DESC LIMIT 50
                    """, uuid.UUID(owner_id),
                )
            return [dict(row) for row in rows]
        except Exception as exc:
            logger.warning("Learning history unavailable: %s: %s", type(exc).__name__, exc)
            return []

    async def recommendations(self, owner_id: str) -> list[dict]:
        if self._pool is None:
            return []
        try:
            async with self._pool.acquire() as conn:
                rows = await conn.fetch(
                    """
                    SELECT c.name AS concept, 'Review a concept you are still learning.' AS reason
                    FROM user_concepts uc JOIN concepts c USING (concept_id)
                    WHERE uc.owner_id = $1 AND uc.mastery_score < 0.5
                    ORDER BY uc.mastery_score ASC, uc.last_seen_at ASC LIMIT 5
                    """, uuid.UUID(owner_id),
                )
            return [dict(row) for row in rows]
        except Exception as exc:
            logger.warning("Recommendations unavailable: %s: %s", type(exc).__name__, exc)
            return []