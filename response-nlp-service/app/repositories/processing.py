"""Processing-status queries."""

from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models.response_processing import ConceptStatus, ResponseProcessing
from app.repositories.base import BaseRepository

logger = get_logger(__name__)

# How long a worker may hold a generation before another may take it. Must
# comfortably exceed a slow LLM call plus persistence, or a live worker's row
# gets stolen mid-run; long enough that a crash is not detected instantly is
# the correct trade, since duplicate work is worse than delayed recovery.
LEASE_SECONDS = 300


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

    async def claim(self, generation_id: uuid.UUID) -> ResponseProcessing | None:
        """Atomically take ownership of a generation for processing.

        Returns the claimed row, or None when the claim was refused because the
        generation is already `processing` (another worker holds it) or
        `completed` (nothing to do). The caller distinguishes those by reading
        the current status.

        Written as a single guarded upsert rather than SELECT-then-UPDATE. Two
        workers running `SELECT status` concurrently both see 'pending', both
        decide to proceed, and both process the same generation — duplicating
        LLM spend and racing on the same rows. The `WHERE` clause on the
        DO UPDATE makes the transition itself the lock: exactly one statement
        can move a row out of pending/failed, and the loser gets no row back.

        attempt_count increments here, not on completion, so a run that dies
        without ever reporting back still leaves evidence it was tried.
        """
        table = ResponseProcessing.__table__
        stmt = (
            pg_insert(table)
            .values(
                generation_id=generation_id,
                concept_status=ConceptStatus.PROCESSING.value,
                attempt_count=1,
                started_at=func.now(),
                updated_at=func.now(),
                lease_expires_at=func.now()
                + text(f"interval '{LEASE_SECONDS} seconds'"),
            )
            .on_conflict_do_update(
                index_elements=["generation_id"],
                set_={
                    "concept_status": ConceptStatus.PROCESSING.value,
                    "attempt_count": table.c.attempt_count + 1,
                    "started_at": func.now(),
                    "completed_at": None,
                    # Cleared so a stale error from a previous attempt cannot be
                    # mistaken for the outcome of this one.
                    "last_error": None,
                    "updated_at": func.now(),
                    "lease_expires_at": func.now()
                    + text(f"interval '{LEASE_SECONDS} seconds'"),
                },
                # An EXPIRED lease is claimable too. That is what makes a
                # worker killed mid-run recoverable: without it, the row stays
                # 'processing' forever and no one may touch it.
                where=table.c.concept_status.in_(
                    [ConceptStatus.PENDING.value, ConceptStatus.FAILED.value]
                )
                | (
                    (table.c.concept_status == ConceptStatus.PROCESSING.value)
                    & (table.c.lease_expires_at < func.now())
                ),
            )
            .returning(table.c.generation_id)
        )

        claimed = (await self.session.execute(stmt)).first()
        if claimed is None:
            return None
        return await self.session.get(ResponseProcessing, generation_id)

    async def mark_completed(self, generation_id: uuid.UUID) -> None:
        await self.session.execute(
            update(ResponseProcessing)
            .where(ResponseProcessing.generation_id == generation_id)
            .values(
                concept_status=ConceptStatus.COMPLETED.value,
                completed_at=func.now(),
                last_error=None,
                updated_at=func.now(),
                lease_expires_at=None,
            )
        )

    async def mark_failed(self, generation_id: uuid.UUID, error: str) -> None:
        """Record a failure.

        Truncated because last_error is TEXT with no bound and a driver
        traceback can run to kilobytes; the first 2000 characters carry the
        cause, and the rest belongs in the logs.
        """
        await self.session.execute(
            update(ResponseProcessing)
            .where(ResponseProcessing.generation_id == generation_id)
            .values(
                concept_status=ConceptStatus.FAILED.value,
                last_error=error[:2000],
                completed_at=None,
                updated_at=func.now(),
                lease_expires_at=None,
            )
        )

    async def ensure_row(self, generation_id: uuid.UUID) -> ResponseProcessing:
        """Create the pending row if it does not exist yet."""
        table = ResponseProcessing.__table__
        await self.session.execute(
            pg_insert(table)
            .values(generation_id=generation_id)
            .on_conflict_do_nothing(index_elements=["generation_id"])
        )
        row = await self.session.get(ResponseProcessing, generation_id)
        assert row is not None
        return row

    async def reset(self, generation_id: uuid.UUID) -> None:
        """Force a completed generation back to pending, for reprocessing."""
        await self.session.execute(
            update(ResponseProcessing)
            .where(ResponseProcessing.generation_id == generation_id)
            .values(
                concept_status=ConceptStatus.PENDING.value,
                completed_at=None,
                last_error=None,
                updated_at=func.now(),
            )
        )

    async def renew_lease(self, generation_id: uuid.UUID) -> None:
        """Extend the lease of a run still in progress."""
        await self.session.execute(
            update(ResponseProcessing)
            .where(
                ResponseProcessing.generation_id == generation_id,
                ResponseProcessing.concept_status == ConceptStatus.PROCESSING.value,
            )
            .values(
                lease_expires_at=func.now()
                + text(f"interval '{LEASE_SECONDS} seconds'"),
                updated_at=func.now(),
            )
        )

    async def reclaim_expired(self, limit: int = 100) -> list[uuid.UUID]:
        """Return rows whose lease expired to `failed`, so they can be retried.

        Moved to `failed` rather than `pending` deliberately: the attempt did
        happen and did not finish, and last_error records why the row is back.
        Silently resetting to pending would erase the evidence that a worker
        died here — which is exactly what you need when it keeps happening.
        """
        stmt = (
            update(ResponseProcessing)
            .where(
                ResponseProcessing.generation_id.in_(
                    select(ResponseProcessing.generation_id)
                    .where(
                        ResponseProcessing.concept_status
                        == ConceptStatus.PROCESSING.value,
                        ResponseProcessing.lease_expires_at < func.now(),
                    )
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                    .scalar_subquery()
                )
            )
            .values(
                concept_status=ConceptStatus.FAILED.value,
                last_error="Processing lease expired; worker presumed dead.",
                lease_expires_at=None,
                updated_at=func.now(),
            )
            .returning(ResponseProcessing.generation_id)
        )
        return list((await self.session.execute(stmt)).scalars().all())

    async def list_stuck(self, limit: int = 100) -> Sequence[ResponseProcessing]:
        stmt = (
            select(ResponseProcessing)
            .where(
                ResponseProcessing.concept_status == ConceptStatus.PROCESSING.value,
                ResponseProcessing.lease_expires_at < func.now(),
            )
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all()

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
