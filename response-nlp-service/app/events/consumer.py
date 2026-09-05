"""Outbox consumer.

Polls `outbox_events`, routes each event to its handler, and records delivery.

Polling rather than LISTEN/NOTIFY: NOTIFY is fire-and-forget and is lost if no
session is listening at that moment, so it can accelerate a poll loop but cannot
replace it without reintroducing the possibility of a dropped event. The outbox
row is the durable signal; polling is just how often we look at it.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.logging import get_logger
from app.core.metrics import events_delivered, events_failed
from app.events.handlers import EventHandler, build_handlers
from app.repositories.outbox import OutboxRepository
from app.services.concept_processing_service import ConceptProcessingService

logger = get_logger(__name__)


@dataclass
class ConsumerStats:
    polls: int = 0
    delivered: int = 0
    failed: int = 0
    skipped: int = 0
    unroutable: int = 0
    errors: list[str] = field(default_factory=list)


class EventConsumer:
    """Drains the outbox. Safe to run in several processes at once."""

    def __init__(
        self,
        session_factory: async_sessionmaker,
        processing: ConceptProcessingService,
        *,
        handlers: dict[str, EventHandler] | None = None,
        batch_size: int = 20,
        poll_interval: float = 1.0,
    ) -> None:
        self.session_factory = session_factory
        self.handlers = handlers or build_handlers(processing)
        self.batch_size = batch_size
        self.poll_interval = poll_interval
        self.stats = ConsumerStats()
        self._running = False
        self._task: asyncio.Task | None = None

    async def drain_once(self) -> int:
        """Claim a batch, handle it, record outcomes. Returns events handled.

        The claim commits before any handler runs. Holding the claim
        transaction open across handler execution would keep a database
        transaction alive for the length of an LLM call — and the handler needs
        its own sessions anyway, which would deadlock against the claim's locks.
        """
        self.stats.polls += 1

        async with self.session_factory() as session:
            events = await OutboxRepository(session).claim_batch(self.batch_size)
            claimed = [
                (e.event_id, e.event_type, dict(e.payload)) for e in events
            ]
            await session.commit()

        if not claimed:
            return 0

        for event_id, event_type, payload in claimed:
            handler = self.handlers.get(event_type)

            if handler is None:
                # Marked published, not failed: this consumer is simply not
                # interested. Leaving it pending would make it retry forever.
                logger.debug("no handler", extra={"event_type": event_type})
                self.stats.unroutable += 1
                await self._record(event_id, None)
                continue

            try:
                await handler(payload)
            except Exception as exc:  # noqa: BLE001 - recorded for retry
                message = f"{type(exc).__name__}: {exc}"
                logger.warning(
                    "event delivery failed",
                    extra={"event_id": str(event_id), "error": message},
                )
                self.stats.failed += 1
                self.stats.errors.append(message)
                events_failed.inc()
                await self._record(event_id, message)
                continue

            self.stats.delivered += 1
            events_delivered.inc()
            await self._record(event_id, None)

        return len(claimed)

    async def _record(self, event_id, error: str | None) -> None:
        async with self.session_factory() as session:
            repo = OutboxRepository(session)
            if error is None:
                await repo.mark_published(event_id)
            else:
                await repo.mark_failed(event_id, error)
            await session.commit()

    async def drain(self, max_batches: int = 100) -> int:
        """Handle everything currently deliverable. Used by tests and startup."""
        total = 0
        for _ in range(max_batches):
            handled = await self.drain_once()
            if handled == 0:
                break
            total += handled
        return total

    # --- background loop -------------------------------------------------

    async def run_forever(self) -> None:
        self._running = True
        logger.info(
            "event consumer started",
            extra={"poll_interval": self.poll_interval, "batch": self.batch_size},
        )
        while self._running:
            try:
                handled = await self.drain_once()
                # Back off only when idle; keep draining while there is work.
                if handled == 0:
                    await asyncio.sleep(self.poll_interval)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - the loop must never die
                logger.exception("consumer loop error")
                await asyncio.sleep(self.poll_interval)
        logger.info("event consumer stopped")

    def start(self) -> asyncio.Task:
        self._task = asyncio.create_task(self.run_forever(), name="outbox-consumer")
        return self._task

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None


def build_consumer(
    session_factory: async_sessionmaker,
    processing: ConceptProcessingService,
    **kwargs,
) -> EventConsumer:
    return EventConsumer(session_factory, processing, **kwargs)
