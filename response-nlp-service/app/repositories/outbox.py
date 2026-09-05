"""Outbox claim and delivery bookkeeping."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models.outbox import OutboxEvent, OutboxStatus
from app.repositories.base import BaseRepository

logger = get_logger(__name__)

# Doubling backoff, capped. A poison event retries at 2s, 4s, 8s ... rather
# than spinning the consumer at full speed against a permanent failure.
BASE_BACKOFF_SECONDS = 2
MAX_BACKOFF_SECONDS = 300
MAX_ATTEMPTS = 5


class OutboxRepository(BaseRepository[OutboxEvent]):
    model = OutboxEvent

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def enqueue(
        self,
        event_type: str,
        aggregate_id: uuid.UUID,
        payload: dict[str, Any],
    ) -> OutboxEvent:
        """Write an event by hand.

        The database trigger already emits response.created for every
        generation, so this exists for other event types and for tests — not
        for the main path. Calling it for a generation would produce a
        duplicate event, which the consumer tolerates (processing is
        idempotent) but which is still noise.
        """
        stmt = (
            pg_insert(OutboxEvent.__table__)
            .values(
                event_type=event_type, aggregate_id=aggregate_id, payload=payload
            )
            .returning(OutboxEvent.__table__.c.event_id)
        )
        event_id = (await self.session.execute(stmt)).scalar_one()
        row = await self.session.get(OutboxEvent, event_id)
        assert row is not None
        return row

    async def claim_batch(self, limit: int = 20) -> Sequence[OutboxEvent]:
        """Atomically take a batch of deliverable events.

        FOR UPDATE SKIP LOCKED is what makes several consumer processes safe:
        each transaction locks the rows it selects and *skips* rows another
        consumer already holds, instead of blocking behind them. Without it,
        two consumers either serialise on the same rows or both deliver the
        same event.

        The status moves to `publishing` in the same statement, so a consumer
        that dies mid-delivery leaves a visibly stuck row rather than one that
        silently looks pending forever.
        """
        claimable = (
            select(OutboxEvent.event_id)
            .where(
                OutboxEvent.status.in_(
                    [OutboxStatus.PENDING.value, OutboxStatus.FAILED.value]
                ),
                OutboxEvent.available_at <= func.now(),
                OutboxEvent.attempt_count < MAX_ATTEMPTS,
            )
            .order_by(OutboxEvent.created_at)
            .limit(limit)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )

        stmt = (
            update(OutboxEvent)
            .where(OutboxEvent.event_id.in_(claimable))
            .values(
                status=OutboxStatus.PUBLISHING.value,
                attempt_count=OutboxEvent.attempt_count + 1,
            )
            .returning(OutboxEvent.event_id)
        )

        ids = list((await self.session.execute(stmt)).scalars().all())
        if not ids:
            return []

        rows = await self.session.scalars(
            select(OutboxEvent)
            .where(OutboxEvent.event_id.in_(ids))
            .order_by(OutboxEvent.created_at)
        )
        return rows.all()

    async def mark_published(self, event_id: uuid.UUID) -> None:
        await self.session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.event_id == event_id)
            .values(
                status=OutboxStatus.PUBLISHED.value,
                published_at=func.now(),
                last_error=None,
            )
        )

    async def mark_failed(self, event_id: uuid.UUID, error: str) -> None:
        """Record a delivery failure and schedule the retry."""
        row = await self.session.get(OutboxEvent, event_id)
        attempts = row.attempt_count if row else 1
        delay = min(BASE_BACKOFF_SECONDS * (2 ** max(attempts - 1, 0)),
                    MAX_BACKOFF_SECONDS)

        await self.session.execute(
            update(OutboxEvent)
            .where(OutboxEvent.event_id == event_id)
            .values(
                status=OutboxStatus.FAILED.value,
                last_error=error[:2000],
                available_at=func.now() + text(f"interval '{delay} seconds'"),
            )
        )

    async def count_by_status(self, status: OutboxStatus) -> int:
        return int(
            await self.session.scalar(
                select(func.count())
                .select_from(OutboxEvent)
                .where(OutboxEvent.status == status.value)
            )
            or 0
        )

    async def for_aggregate(self, aggregate_id: uuid.UUID) -> Sequence[OutboxEvent]:
        return (
            await self.session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.aggregate_id == aggregate_id)
                .order_by(OutboxEvent.created_at)
            )
        ).all()

    async def reclaim_stale(self, older_than_seconds: int = 300) -> int:
        """Return events stuck in `publishing` to the queue.

        A consumer killed mid-delivery leaves its claim behind. Nothing else
        would ever pick those up, so the event would be lost — the one way this
        design can silently drop work.
        """
        result = await self.session.execute(
            update(OutboxEvent)
            .where(
                OutboxEvent.status == OutboxStatus.PUBLISHING.value,
                OutboxEvent.created_at
                < func.now() - text(f"interval '{older_than_seconds} seconds'"),
            )
            .values(status=OutboxStatus.PENDING.value, available_at=func.now())
        )
        return result.rowcount or 0
