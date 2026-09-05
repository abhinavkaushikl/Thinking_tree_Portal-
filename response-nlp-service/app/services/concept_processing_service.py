"""End-to-end concept processing for one generation.

    generation_id
      -> load generation
      -> NLP candidate extraction
      -> candidate filtering
      -> LLM semantic validation
      -> canonicalization
      -> persist concepts
      -> persist generation_concepts
      -> mark completed

WHY THIS SERVICE OWNS ITS TRANSACTIONS
--------------------------------------
Every other service in this codebase takes an ``AsyncSession`` and never
commits, leaving the boundary to the request. This one takes a *session
factory* instead, because it needs three separate transactions:

  1. CLAIM      set status=processing, bump attempt_count  -- committed alone,
                so other workers can see the claim immediately.
  2. WORK       concepts + links + status=completed        -- one transaction,
                so a generation is never left half-linked.
  3. FAILURE    status=failed, last_error                  -- a NEW transaction.

Step 3 is the reason. If the failure status were written in the same
transaction as the work, the rollback that discards the failed work would also
discard the record that it failed — leaving the row stuck in `processing`
forever with no explanation. The failure note has to outlive the rollback.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.cache import get_cache
from app.core.logging import get_logger
from app.core.metrics import (
    llm_validation_failed,
    llm_validation_latency,
    llm_validation_total,
    nlp_candidate_count,
    nlp_concept_count,
    nlp_processing_failed,
    nlp_processing_latency,
    nlp_processing_success,
    nlp_processing_total,
)
from app.core.retry import RetryPolicy, retry_async
from app.db.models.response_processing import ConceptStatus
from app.llm.base import LLMError, LLMProvider
from app.nlp import extract_candidates_async
from app.repositories.generation import GenerationRepository
from app.repositories.processing import ProcessingRepository
from app.services.concept_persistence_service import (
    DEFAULT_MIN_CONFIDENCE,
    ConceptPersistenceService,
)

logger = get_logger(__name__)


class ProcessingOutcome(StrEnum):
    """What actually happened, distinct from the resulting status.

    `completed` and `already_completed` both leave the row in `completed`, but
    only one of them did work — a caller retrying a batch needs to tell those
    apart, and so does anyone reading the logs.
    """

    COMPLETED = "completed"
    ALREADY_COMPLETED = "already_completed"
    LOCKED = "locked"
    NOT_FOUND = "not_found"
    FAILED = "failed"


@dataclass(slots=True)
class ProcessingReport:
    generation_id: uuid.UUID
    outcome: ProcessingOutcome
    status: ConceptStatus
    candidates_extracted: int = 0
    concepts_validated: int = 0
    concepts_created: int = 0
    concepts_reused: int = 0
    links_written: int = 0
    duration_ms: float = 0.0
    error: str | None = None
    concept_names: list[str] = field(default_factory=list)
    # Carried through so the structured log line can name the event and
    # session that caused this run, not just the generation.
    session_id: uuid.UUID | None = None
    event_id: uuid.UUID | None = None
    attempt_count: int = 0
    llm_latency_ms: float = 0.0

    @property
    def did_work(self) -> bool:
        return self.outcome == ProcessingOutcome.COMPLETED

    def log_fields(self) -> dict:
        """The observability contract for one processing operation.

        Every field the runbook needs, on every line, so an incident can be
        reconstructed from logs alone without joining against the database.
        """
        return {
            "event_id": str(self.event_id) if self.event_id else None,
            "generation_id": str(self.generation_id),
            "session_id": str(self.session_id) if self.session_id else None,
            "candidate_count": self.candidates_extracted,
            "validated_concept_count": self.concepts_validated,
            "llm_latency": round(self.llm_latency_ms, 2),
            "processing_latency": round(self.duration_ms, 2),
            "attempt_count": self.attempt_count,
            "status": self.status.value,
            "outcome": self.outcome.value,
        }


class ConceptProcessingService:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        llm_provider: LLMProvider,
        *,
        min_confidence: float = DEFAULT_MIN_CONFIDENCE,
        retry_policy: RetryPolicy | None = None,
        cache=None,
    ) -> None:
        self.session_factory = session_factory
        self.llm = llm_provider
        self.min_confidence = min_confidence
        self.retry_policy = retry_policy or RetryPolicy()
        self._cache = cache

    # --- state helpers ---------------------------------------------------

    @property
    def cache(self):
        if self._cache is None:
            self._cache = get_cache()
        return self._cache

    async def _claim(
        self, generation_id: uuid.UUID
    ) -> tuple[bool, ConceptStatus, bool]:
        """Try to take the generation. Returns (claimed, status, exists)."""
        async with self.session_factory() as session:
            generation = await GenerationRepository(session).get_generation(
                generation_id
            )
            if generation is None:
                return False, ConceptStatus.PENDING, False

            processing = ProcessingRepository(session)
            await processing.ensure_row(generation_id)
            claimed = await processing.claim(generation_id)

            if claimed is not None:
                await session.commit()
                return True, ConceptStatus.PROCESSING, True

            current = await processing.get_processing_status(generation_id)
            await session.commit()
            status = (
                ConceptStatus(current.concept_status)
                if current
                else ConceptStatus.PENDING
            )
            return False, status, True

    async def _fail(self, generation_id: uuid.UUID, error: str) -> None:
        """Record a failure in its own transaction — see the module docstring."""
        try:
            async with self.session_factory() as session:
                await ProcessingRepository(session).mark_failed(generation_id, error)
                await session.commit()
        except Exception:  # noqa: BLE001
            # If even this fails the row stays in `processing` and will be
            # picked up by a stale-claim sweep. Never mask the original error.
            logger.exception(
                "could not record failure",
                extra={"generation_id": str(generation_id)},
            )

    # --- pipeline --------------------------------------------------------

    async def process_generation(
        self,
        generation_id: uuid.UUID,
        *,
        force: bool = False,
        event_id: uuid.UUID | None = None,
        session_id: uuid.UUID | None = None,
    ) -> ProcessingReport:
        """Run the full pipeline for one generation.

        Idempotent: a generation already `completed` returns immediately
        without re-running the LLM or touching the database. `force=True`
        resets it to pending first — the recovery path, for when the pipeline
        itself has changed.
        """
        started = time.perf_counter()
        nlp_processing_total.inc()

        if force:
            async with self.session_factory() as session:
                repo = ProcessingRepository(session)
                await repo.ensure_row(generation_id)
                await repo.reset(generation_id)
                await session.commit()

        claimed, status, exists = await self._claim(generation_id)

        if not exists:
            logger.warning(
                "generation not found", extra={"generation_id": str(generation_id)}
            )
            return ProcessingReport(
                generation_id=generation_id,
                outcome=ProcessingOutcome.NOT_FOUND,
                status=ConceptStatus.PENDING,
                error="Generation does not exist.",
                event_id=event_id,
                session_id=session_id,
            )

        if not claimed:
            outcome = (
                ProcessingOutcome.ALREADY_COMPLETED
                if status == ConceptStatus.COMPLETED
                else ProcessingOutcome.LOCKED
            )
            logger.info(
                "skipping generation",
                extra={"generation_id": str(generation_id), "outcome": outcome.value},
            )
            return ProcessingReport(
                generation_id=generation_id,
                outcome=outcome,
                status=status,
                event_id=event_id,
                session_id=session_id,
            )

        try:
            report = await self._run(generation_id)
        except Exception as exc:  # noqa: BLE001 - recorded, then re-raised as report
            message = f"{type(exc).__name__}: {exc}"
            logger.exception(
                "processing failed", extra={"generation_id": str(generation_id)}
            )
            await self._fail(generation_id, message)
            nlp_processing_failed.inc()

            failed = ProcessingReport(
                generation_id=generation_id,
                outcome=ProcessingOutcome.FAILED,
                status=ConceptStatus.FAILED,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                error=message,
                event_id=event_id,
                session_id=session_id,
            )
            await self._enrich(failed)
            nlp_processing_latency.observe(failed.duration_ms / 1000, outcome="failed")
            logger.error("processing failed", extra=failed.log_fields())
            return failed

        report.duration_ms = round((time.perf_counter() - started) * 1000, 2)
        report.event_id = event_id
        report.session_id = session_id
        await self._enrich(report)

        nlp_processing_success.inc()
        nlp_processing_latency.observe(report.duration_ms / 1000, outcome="completed")
        nlp_candidate_count.observe(report.candidates_extracted)
        nlp_concept_count.observe(report.links_written)

        # The cached view is now stale by definition; drop it on the write path
        # rather than waiting for a TTL to expire, or a reprocess would be
        # invisible to readers for up to an hour.
        await self.cache.invalidate_generation(generation_id)

        logger.info("processing complete", extra=report.log_fields())
        return report

    async def _enrich(self, report: ProcessingReport) -> None:
        """Fill in session_id and attempt_count for the log line.

        Best-effort: observability must never be the reason a request fails.
        """
        try:
            async with self.session_factory() as session:
                if report.session_id is None:
                    generation = await GenerationRepository(session).get_generation(
                        report.generation_id
                    )
                    if generation is not None:
                        report.session_id = generation.session_id
                state = await ProcessingRepository(session).get_processing_status(
                    report.generation_id
                )
                if state is not None:
                    report.attempt_count = state.attempt_count
        except Exception:  # noqa: BLE001
            logger.debug("could not enrich report", exc_info=True)

    async def _run(self, generation_id: uuid.UUID) -> ProcessingReport:
        """The work itself. One transaction: concepts, links and completion.

        The LLM call is deliberately made OUTSIDE the write transaction. A
        network call that can take thirty seconds must not hold a database
        transaction open for its duration — that is how connection pools are
        exhausted and how idle-in-transaction locks accumulate.
        """
        async with self.session_factory() as session:
            generation = await GenerationRepository(session).get_generation(
                generation_id
            )
            if generation is None:
                raise RuntimeError("Generation vanished after being claimed")
            text = generation.full_response
            # The user's own question. This is what lets the validator ask
            # "would someone exploring THIS want to click that?" rather than
            # only "does this look technical?".
            topic = generation.user_query

        # --- NLP (pure, CPU-bound — run off the event loop) ---
        extraction = await extract_candidates_async(text)

        if not extraction.candidates:
            async with self.session_factory() as session:
                await ProcessingRepository(session).mark_completed(generation_id)
                await session.commit()
            return ProcessingReport(
                generation_id=generation_id,
                outcome=ProcessingOutcome.COMPLETED,
                status=ConceptStatus.COMPLETED,
            )

        # --- LLM (network, outside any transaction) ---
        llm_started = time.perf_counter()
        llm_validation_total.inc()

        async def call_llm():
            return await self.llm.validate_concepts(text, extraction.terms, topic)

        try:
            # Retries only transient provider failures — a timeout or a rate
            # limit. A schema violation is permanent and re-raises immediately
            # rather than burning quota on an identical failure.
            validation = await retry_async(
                call_llm, policy=self.retry_policy, name="llm.validate_concepts"
            )
        except LLMError:
            llm_validation_failed.inc()
            llm_validation_latency.observe(time.perf_counter() - llm_started)
            raise
        except Exception as exc:
            llm_validation_failed.inc()
            llm_validation_latency.observe(time.perf_counter() - llm_started)
            raise LLMError(f"Unexpected provider failure: {exc}") from exc

        llm_ms = (time.perf_counter() - llm_started) * 1000
        llm_validation_latency.observe(llm_ms / 1000)

        # --- persist + complete, atomically ---
        async with self.session_factory() as session:
            persistence = await ConceptPersistenceService(session).persist(
                generation_id,
                validation,
                extraction=extraction,
                min_confidence=self.min_confidence,
            )
            await ProcessingRepository(session).mark_completed(generation_id)
            await session.commit()

        return ProcessingReport(
            generation_id=generation_id,
            outcome=ProcessingOutcome.COMPLETED,
            status=ConceptStatus.COMPLETED,
            llm_latency_ms=llm_ms,
            candidates_extracted=len(extraction),
            concepts_validated=len(validation.explorable),
            concepts_created=persistence.concepts_created,
            concepts_reused=persistence.concepts_reused,
            links_written=persistence.links_written,
            concept_names=persistence.concept_names,
        )
