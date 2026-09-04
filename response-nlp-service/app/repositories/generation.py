"""Generation queries."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models.generation import Generation
from app.repositories.base import BaseRepository

logger = get_logger(__name__)


class GenerationRepository(BaseRepository[Generation]):
    model = Generation

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def get_generation(self, generation_id: uuid.UUID) -> Generation | None:
        """Fetch one generation by id. Returns None when absent.

        Absence is an expected outcome, not an exception: callers routinely ask
        about generations that were purged or never existed, and raising here
        would make the ordinary case cost a try/except.
        """
        generation = await self.session.get(Generation, generation_id)
        if generation is None:
            logger.debug(
                "generation not found", extra={"generation_id": str(generation_id)}
            )
        return generation

    async def get_children(self, generation_id: uuid.UUID) -> Sequence[Generation]:
        """Direct children, oldest first."""
        stmt = (
            select(Generation)
            .where(Generation.parent_generation_id == generation_id)
            .order_by(Generation.created_at)
        )
        return (await self.session.scalars(stmt)).all()

    async def get_by_session(
        self, session_id: uuid.UUID, *, limit: int = 100, offset: int = 0
    ) -> Sequence[Generation]:
        stmt = (
            select(Generation)
            .where(Generation.session_id == session_id)
            .order_by(Generation.created_at)
            .limit(limit)
            .offset(offset)
        )
        return (await self.session.scalars(stmt)).all()

    async def get_root(self, session_id: uuid.UUID) -> Generation | None:
        stmt = select(Generation).where(
            Generation.session_id == session_id,
            Generation.parent_generation_id.is_(None),
        )
        return await self.session.scalar(stmt)
