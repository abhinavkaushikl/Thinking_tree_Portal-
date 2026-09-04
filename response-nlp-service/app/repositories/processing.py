"""Processing-status queries."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models.response_processing import ConceptStatus, ResponseProcessing
from app.repositories.base import BaseRepository

logger = get_logger(__name__)


class ProcessingRepository(BaseRepository[ResponseProcessing]):
    model = ResponseProcessing

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def get_processing_status(
        self, generation_id: uuid.UUID
    ) -> ResponseProcessing | None:
        """Fetch the processing row for a generation, or None if never enqueued.

        None is meaningful and distinct from ``pending``: it means no worker has
        ever been told about this generation, whereas ``pending`` means it is
        enqueued and waiting.
        """
        return await self.session.get(ResponseProcessing, generation_id)

    async def list_by_status(
        self, status: ConceptStatus, *, limit: int = 100
    ) -> Sequence[ResponseProcessing]:
        """Oldest-updated first — the order a worker should claim work in."""
        stmt = (
            select(ResponseProcessing)
            .where(ResponseProcessing.concept_status == status.value)
            .order_by(ResponseProcessing.updated_at)
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all()
