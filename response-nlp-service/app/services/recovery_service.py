"""Crash recovery.

Two ways work can get stranded, both of which this sweep unsticks:

  response_processing stuck in `processing`  -- a worker died holding a lease
  outbox_events stuck in `publishing`        -- a consumer died holding a claim

Neither is reachable by the normal path: the claim guards only admit
pending/failed rows, so without this sweep both states are permanent and the
generation is silently lost. That is the failure mode this service exists to
make impossible.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics import recovery_reclaimed
from app.repositories.outbox import OutboxRepository
from app.repositories.processing import ProcessingRepository

logger = get_logger(__name__)


@dataclass
class RecoveryReport:
    processing_reclaimed: int = 0
    events_reclaimed: int = 0

    @property
    def total(self) -> int:
        return self.processing_reclaimed + self.events_reclaimed


class RecoveryService:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        *,
        interval_seconds: float = 60.0,
        stale_event_seconds: int = 300,
    ) -> None:
        self.session_factory = session_factory
        self.interval = interval_seconds
        self.stale_event_seconds = stale_event_seconds
        self._task: asyncio.Task | None = None
        self._running = False

    async def sweep(self) -> RecoveryReport:
        """One pass. Safe to run concurrently in several processes."""
        report = RecoveryReport()

        async with self.session_factory() as session:
            reclaimed = await ProcessingRepository(session).reclaim_expired()
            await session.commit()
            report.processing_reclaimed = len(reclaimed)
            if reclaimed:
                logger.warning(
                    "reclaimed generations from expired leases",
                    extra={
                        "count": len(reclaimed),
                        "generation_ids": [str(g) for g in reclaimed[:20]],
                    },
                )

        async with self.session_factory() as session:
            report.events_reclaimed = await OutboxRepository(session).reclaim_stale(
                self.stale_event_seconds
            )
            await session.commit()
            if report.events_reclaimed:
                logger.warning(
                    "reclaimed stale outbox events",
                    extra={"count": report.events_reclaimed},
                )

        if report.total:
            recovery_reclaimed.inc(report.total)
        return report

    async def run_forever(self) -> None:
        self._running = True
        logger.info("recovery sweeper started", extra={"interval": self.interval})

        # Sweep once at startup: the most likely reason this process is
        # starting is that the previous one died, and its leases are exactly
        # what needs reclaiming.
        try:
            await self.sweep()
        except Exception:  # noqa: BLE001
            logger.exception("startup recovery sweep failed")

        while self._running:
            await asyncio.sleep(self.interval)
            if not self._running:
                break
            try:
                await self.sweep()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the sweeper must never die
                logger.exception("recovery sweep failed")

        logger.info("recovery sweeper stopped")

    def start(self) -> asyncio.Task:
        self._task = asyncio.create_task(self.run_forever(), name="recovery-sweeper")
        return self._task

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None


def build_recovery_service(session_factory: async_sessionmaker) -> RecoveryService:
    return RecoveryService(
        session_factory,
        interval_seconds=settings.recovery_interval_seconds,
        stale_event_seconds=settings.events_stale_claim_seconds,
    )
