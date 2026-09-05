"""Production reliability: idempotency, retries, cache, recovery, metrics."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import delete, func, select, text, update

from app.cache import RedisCache
from app.core.metrics import registry
from app.core.retry import (
    RetryPolicy,
    is_rate_limit,
    is_transient,
    retry_async,
)
from app.db.models import (
    ConceptStatus,
    Generation,
    GenerationConcept,
    OutboxEvent,
    OutboxStatus,
)
from app.db.models.response_processing import ResponseProcessing
from app.db.session import SessionFactory
from app.events import EventConsumer
from app.llm import MockLLMProvider
from app.llm.base import LLMProviderError, LLMResponseError, LLMTimeoutError
from app.repositories.processing import LEASE_SECONDS, ProcessingRepository
from app.services.concept_processing_service import (
    ConceptProcessingService,
    ProcessingOutcome,
)
from app.services.recovery_service import RecoveryService

pytestmark = pytest.mark.integration

TEXT = "Transformers use self-attention to model relationships between tokens."
FAST = RetryPolicy(max_attempts=3, base_delay=0.01, max_delay=0.05, jitter=False)


@pytest.fixture
async def generation():
    gen_id = uuid.uuid4()
    async with SessionFactory() as s:
        s.add(
            Generation(
                generation_id=gen_id,
                session_id=uuid.uuid4(),
                full_response=TEXT,
                user_query="q",
                model="m",
                prompt_version="v",
            )
        )
        await s.commit()
    yield gen_id
    async with SessionFactory() as s:
        obj = await s.get(Generation, gen_id)
        if obj is not None:
            await s.delete(obj)
            await s.commit()


def service(provider=None, **kw) -> ConceptProcessingService:
    return ConceptProcessingService(
        SessionFactory, provider or MockLLMProvider(), retry_policy=FAST, **kw
    )


async def concept_count(gen_id) -> int:
    async with SessionFactory() as s:
        return int(
            await s.scalar(
                select(func.count())
                .select_from(GenerationConcept)
                .where(GenerationConcept.generation_id == gen_id)
            )
            or 0
        )


async def status_of(gen_id) -> str | None:
    async with SessionFactory() as s:
        row = await s.get(ResponseProcessing, gen_id)
        return row.concept_status if row else None


# --- 1. duplicate events -------------------------------------------------


class TestDuplicateEvents:
    async def test_three_identical_events_produce_one_result(self, generation):
        """response.created(G001) x3 -> one logical processing result."""
        from app.repositories.outbox import OutboxRepository

        async with SessionFactory() as s:
            payload = {
                "event_type": "response.created",
                "event_id": str(uuid.uuid4()),
                "generation_id": str(generation),
                "session_id": str(uuid.uuid4()),
                "parent_generation_id": None,
            }
            repo = OutboxRepository(s)
            for _ in range(2):  # plus the one the trigger already wrote
                await repo.enqueue("response.created", generation, dict(payload))
            await s.commit()

        consumer = EventConsumer(SessionFactory, service())
        await consumer.drain()

        async with SessionFactory() as s:
            events = (
                await s.scalars(
                    select(OutboxEvent).where(OutboxEvent.aggregate_id == generation)
                )
            ).all()
        assert len(events) == 3, "all three events should exist"
        assert all(e.status == OutboxStatus.PUBLISHED.value for e in events)

        # ... but only one processing record and one set of concepts.
        async with SessionFactory() as s:
            records = await s.scalar(
                select(func.count())
                .select_from(ResponseProcessing)
                .where(ResponseProcessing.generation_id == generation)
            )
        assert records == 1
        assert await status_of(generation) == ConceptStatus.COMPLETED.value

        counts = await concept_count(generation)
        assert counts > 0
        # Re-deliver again; the count must not move.
        async with SessionFactory() as s:
            await s.execute(
                update(OutboxEvent)
                .where(OutboxEvent.aggregate_id == generation)
                .values(status=OutboxStatus.PENDING.value, attempt_count=0)
            )
            await s.commit()
        await consumer.drain()
        assert await concept_count(generation) == counts

    async def test_concurrent_processing_yields_one_winner(self, generation):
        """Two workers racing on the same generation: exactly one processes."""
        results = await asyncio.gather(
            service().process_generation(generation),
            service().process_generation(generation),
        )
        outcomes = sorted(r.outcome.value for r in results)
        assert outcomes.count("completed") == 1
        assert outcomes[0] in ("already_completed", "completed", "locked")
        assert await concept_count(generation) > 0

    async def test_unique_constraints_back_the_guarantee(self, generation):
        """Idempotency is enforced by the schema, not only by code paths."""
        async with SessionFactory() as s:
            pk = await s.scalar(
                text(
                    "SELECT count(*) FROM information_schema.table_constraints "
                    "WHERE table_name='generation_concepts' "
                    "AND constraint_type='PRIMARY KEY'"
                )
            )
            assert pk == 1
            proc_pk = await s.scalar(
                text(
                    "SELECT count(*) FROM information_schema.table_constraints "
                    "WHERE table_name='response_processing' "
                    "AND constraint_type='PRIMARY KEY'"
                )
            )
            assert proc_pk == 1


# --- 2. retries ----------------------------------------------------------


class TestRetryClassification:
    @pytest.mark.parametrize(
        "exc",
        [
            LLMTimeoutError("slow"),
            LLMProviderError("503 upstream"),
            LLMProviderError("429 rate limit"),
            ConnectionError("reset"),
            TimeoutError(),
        ],
    )
    def test_transient_errors_retry(self, exc):
        assert is_transient(exc) is True

    @pytest.mark.parametrize(
        "exc",
        [
            LLMResponseError("bad schema"),
            ValueError("nope"),
            TypeError("nope"),
            KeyError("missing"),
        ],
    )
    def test_permanent_errors_do_not_retry(self, exc):
        assert is_transient(exc) is False

    def test_integrity_error_is_permanent_despite_being_a_dbapi_error(self):
        """IntegrityError subclasses DBAPIError; permanent must win.

        Without ordering the checks, a constraint violation would be retried
        forever.
        """
        from sqlalchemy.exc import IntegrityError, OperationalError

        assert is_transient(IntegrityError("dup", None, Exception())) is False
        assert is_transient(OperationalError("conn", None, Exception())) is True

    def test_rate_limit_detection(self):
        assert is_rate_limit(LLMProviderError("429 Too Many Requests"))
        assert is_rate_limit(LLMProviderError("quota exceeded"))
        assert not is_rate_limit(LLMProviderError("bad gateway"))

    def test_backoff_is_exponential_and_capped(self):
        policy = RetryPolicy(base_delay=1.0, max_delay=8.0, jitter=False)
        assert [policy.delay_for(i) for i in range(1, 6)] == [1.0, 2.0, 4.0, 8.0, 8.0]

    def test_jitter_spreads_retries(self):
        """Without jitter, every worker retries at the same instant."""
        policy = RetryPolicy(base_delay=10.0, jitter=True)
        samples = {policy.delay_for(3) for _ in range(50)}
        assert len(samples) > 40


class TestRetryBehaviour:
    async def test_transient_failure_is_retried_then_succeeds(self):
        calls = 0

        async def flaky():
            nonlocal calls
            calls += 1
            if calls < 3:
                raise LLMTimeoutError("slow")
            return "ok"

        assert await retry_async(flaky, policy=FAST) == "ok"
        assert calls == 3

    async def test_permanent_failure_raises_on_first_attempt(self):
        calls = 0

        async def broken():
            nonlocal calls
            calls += 1
            raise LLMResponseError("bad schema")

        with pytest.raises(LLMResponseError):
            await retry_async(broken, policy=FAST)
        assert calls == 1, "a permanent failure must not be retried"

    async def test_attempts_are_bounded(self):
        calls = 0

        async def always_down():
            nonlocal calls
            calls += 1
            raise LLMTimeoutError("down")

        with pytest.raises(LLMTimeoutError):
            await retry_async(always_down, policy=FAST)
        assert calls == FAST.max_attempts

    async def test_llm_timeout_is_retried_inside_processing(self, generation):
        calls = 0

        class Slow:
            async def validate_concepts(self, response, candidates, topic=None):
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise LLMTimeoutError("timed out")
                return await MockLLMProvider().validate_concepts(response, candidates)

        report = await service(Slow()).process_generation(generation)
        assert report.outcome == ProcessingOutcome.COMPLETED
        assert calls == 2

    async def test_schema_violation_is_not_retried_inside_processing(self, generation):
        calls = 0

        class Malformed:
            async def validate_concepts(self, response, candidates, topic=None):
                nonlocal calls
                calls += 1
                raise LLMResponseError("not json")

        report = await service(Malformed()).process_generation(generation)
        assert report.outcome == ProcessingOutcome.FAILED
        assert calls == 1


# --- 3. Redis ------------------------------------------------------------


class TestCacheDegradation:
    async def test_service_works_with_redis_unavailable(self, generation):
        """The whole point: a dead Redis must be invisible to correctness."""
        dead = RedisCache(url="redis://127.0.0.1:1/0", socket_timeout=0.05)
        report = await service(cache=dead).process_generation(generation)

        assert report.outcome == ProcessingOutcome.COMPLETED
        assert await concept_count(generation) > 0

    async def test_cache_operations_never_raise_when_redis_is_down(self):
        dead = RedisCache(url="redis://127.0.0.1:1/0", socket_timeout=0.05)
        gid = uuid.uuid4()

        assert await dead.ping() is False
        assert await dead.get_concepts(gid) is None
        assert await dead.set_concepts(gid, [{"x": 1}]) is False
        assert await dead.get("anything") is None
        assert await dead.delete("a", "b") == 0
        assert await dead.invalidate_generation(gid) == 0
        await dead.close()

    async def test_corrupt_entry_is_treated_as_a_miss(self):
        cache = RedisCache()
        if not await cache.ping():
            pytest.skip("Redis not running")

        key = f"test:corrupt:{uuid.uuid4()}"
        client = await cache._get_client()
        await client.set(key, "{not valid json")
        assert await cache.get(key) is None
        assert await client.get(key) is None, "corrupt entry should be deleted"
        await cache.close()

    async def test_write_path_invalidates_the_cache(self, generation):
        cache = RedisCache()
        if not await cache.ping():
            pytest.skip("Redis not running")

        await cache.set_concepts(generation, [{"stale": True}])
        assert await cache.get_concepts(generation) is not None

        await service(cache=cache).process_generation(generation)
        assert await cache.get_concepts(generation) is None, (
            "a reprocess must not be masked by a stale cache entry"
        )
        await cache.close()

    async def test_postgres_remains_the_source_of_truth(self, generation):
        cache = RedisCache()
        if not await cache.ping():
            pytest.skip("Redis not running")

        await service(cache=cache).process_generation(generation)
        db_count = await concept_count(generation)

        await cache.invalidate_generation(generation)
        assert await cache.get_concepts(generation) is None
        assert await concept_count(generation) == db_count
        await cache.close()


# --- 4/5. structured logging + metrics -----------------------------------


class TestObservability:
    REQUIRED = {
        "event_id",
        "generation_id",
        "session_id",
        "candidate_count",
        "validated_concept_count",
        "llm_latency",
        "processing_latency",
        "attempt_count",
        "status",
    }

    async def test_report_carries_every_required_log_field(self, generation):
        report = await service().process_generation(
            generation, event_id=uuid.uuid4(), session_id=uuid.uuid4()
        )
        assert self.REQUIRED <= set(report.log_fields())

    async def test_log_fields_are_populated_not_just_present(self, generation):
        event_id, session_id = uuid.uuid4(), uuid.uuid4()
        report = await service().process_generation(
            generation, event_id=event_id, session_id=session_id
        )
        fields = report.log_fields()

        assert fields["event_id"] == str(event_id)
        assert fields["generation_id"] == str(generation)
        assert fields["session_id"] == str(session_id)
        assert fields["candidate_count"] > 0
        assert fields["validated_concept_count"] > 0
        assert fields["processing_latency"] > 0
        assert fields["attempt_count"] == 1
        assert fields["status"] == "completed"

    async def test_log_fields_avoid_reserved_logrecord_names(self, generation):
        """A reserved key raises KeyError inside logging itself."""
        import logging

        reserved = set(
            logging.LogRecord("", 0, "", 0, "", (), None).__dict__
        ) | {"message", "asctime", "taskName"}
        report = await service().process_generation(generation)
        assert not (set(report.log_fields()) & reserved)

        logging.getLogger("test").info("ok", extra=report.log_fields())

    @pytest.mark.parametrize(
        "metric",
        [
            "nlp_processing_total",
            "nlp_processing_success",
            "nlp_processing_failed",
            "nlp_candidate_count",
            "nlp_concept_count",
            "llm_validation_total",
            "llm_validation_failed",
            "llm_validation_latency",
        ],
    )
    def test_required_metrics_are_exposed(self, metric):
        assert metric in registry.render()

    async def test_metrics_move_on_success(self, generation):
        from app.core.metrics import nlp_processing_success, nlp_processing_total

        before_total = nlp_processing_total.values[()]
        before_ok = nlp_processing_success.values[()]

        await service().process_generation(generation)

        assert nlp_processing_total.values[()] == before_total + 1
        assert nlp_processing_success.values[()] == before_ok + 1

    async def test_metrics_move_on_failure(self, generation):
        from app.core.metrics import nlp_processing_failed

        class Broken:
            async def validate_concepts(self, response, candidates, topic=None):
                raise LLMResponseError("bad")

        before = nlp_processing_failed.values[()]
        await service(Broken()).process_generation(generation)
        assert nlp_processing_failed.values[()] == before + 1

    def test_render_is_valid_prometheus_exposition(self):
        output = registry.render()
        for line in output.splitlines():
            if not line or line.startswith("#"):
                continue
            name, _, value = line.rpartition(" ")
            assert name, f"malformed exposition line: {line!r}"
            float(value)  # raises if the value is not a number


# --- 6. recovery ---------------------------------------------------------


class TestRecovery:
    async def test_a_crashed_worker_leaves_a_lease_that_expires(self, generation):
        async with SessionFactory() as s:
            repo = ProcessingRepository(s)
            await repo.ensure_row(generation)
            claimed = await repo.claim(generation)
            await s.commit()

        assert claimed is not None
        assert claimed.lease_expires_at is not None
        assert await status_of(generation) == ConceptStatus.PROCESSING.value

    async def test_recovery_reclaims_an_expired_lease(self, generation):
        """Simulates a worker killed mid-processing."""
        async with SessionFactory() as s:
            repo = ProcessingRepository(s)
            await repo.ensure_row(generation)
            await repo.claim(generation)
            # Expire the lease, as if the worker died some time ago.
            await s.execute(
                update(ResponseProcessing)
                .where(ResponseProcessing.generation_id == generation)
                .values(lease_expires_at=func.now() - text("interval '1 hour'"))
            )
            await s.commit()

        report = await RecoveryService(SessionFactory).sweep()
        assert report.processing_reclaimed >= 1
        assert await status_of(generation) == ConceptStatus.FAILED.value

        async with SessionFactory() as s:
            row = await s.get(ResponseProcessing, generation)
            assert "lease expired" in row.last_error.lower()

    async def test_a_reclaimed_generation_processes_on_the_next_attempt(
        self, generation
    ):
        async with SessionFactory() as s:
            repo = ProcessingRepository(s)
            await repo.ensure_row(generation)
            await repo.claim(generation)
            await s.execute(
                update(ResponseProcessing)
                .where(ResponseProcessing.generation_id == generation)
                .values(lease_expires_at=func.now() - text("interval '1 hour'"))
            )
            await s.commit()

        await RecoveryService(SessionFactory).sweep()
        report = await service().process_generation(generation)

        assert report.outcome == ProcessingOutcome.COMPLETED
        assert await concept_count(generation) > 0

    async def test_an_expired_lease_is_directly_claimable(self, generation):
        """Recovery is a safety net, not the only path out of `processing`."""
        async with SessionFactory() as s:
            repo = ProcessingRepository(s)
            await repo.ensure_row(generation)
            await repo.claim(generation)
            await s.execute(
                update(ResponseProcessing)
                .where(ResponseProcessing.generation_id == generation)
                .values(lease_expires_at=func.now() - text("interval '1 hour'"))
            )
            await s.commit()

        async with SessionFactory() as s:
            assert await ProcessingRepository(s).claim(generation) is not None

    async def test_a_live_lease_is_not_stolen(self, generation):
        """Recovery must not interrupt a worker that is still running."""
        async with SessionFactory() as s:
            repo = ProcessingRepository(s)
            await repo.ensure_row(generation)
            await repo.claim(generation)
            await s.commit()

        before = await RecoveryService(SessionFactory).sweep()
        assert await status_of(generation) == ConceptStatus.PROCESSING.value

        # And it is still not claimable by anyone else.
        async with SessionFactory() as s:
            assert await ProcessingRepository(s).claim(generation) is None

        # Only once the lease expires does recovery touch it.
        async with SessionFactory() as s:
            await s.execute(
                update(ResponseProcessing)
                .where(ResponseProcessing.generation_id == generation)
                .values(lease_expires_at=func.now() - text("interval '1 hour'"))
            )
            await s.commit()
        after = await RecoveryService(SessionFactory).sweep()
        assert after.processing_reclaimed > before.processing_reclaimed - 1
        assert await status_of(generation) == ConceptStatus.FAILED.value

    async def test_lease_is_cleared_on_completion(self, generation):
        await service().process_generation(generation)
        async with SessionFactory() as s:
            row = await s.get(ResponseProcessing, generation)
            assert row.concept_status == ConceptStatus.COMPLETED.value
            assert row.lease_expires_at is None

    async def test_recovery_reclaims_stale_outbox_events(self, generation):
        async with SessionFactory() as s:
            await s.execute(
                update(OutboxEvent)
                .where(OutboxEvent.aggregate_id == generation)
                .values(
                    status=OutboxStatus.PUBLISHING.value,
                    created_at=func.now() - text("interval '1 hour'"),
                )
            )
            await s.commit()

        report = await RecoveryService(SessionFactory, stale_event_seconds=60).sweep()
        assert report.events_reclaimed >= 1

        async with SessionFactory() as s:
            events = (
                await s.scalars(
                    select(OutboxEvent).where(OutboxEvent.aggregate_id == generation)
                )
            ).all()
        assert all(e.status == OutboxStatus.PENDING.value for e in events)

    async def test_nothing_is_left_permanently_stuck(self, generation):
        """The end-to-end guarantee: crash -> recover -> completed."""
        async with SessionFactory() as s:
            repo = ProcessingRepository(s)
            await repo.ensure_row(generation)
            await repo.claim(generation)
            await s.execute(
                update(ResponseProcessing)
                .where(ResponseProcessing.generation_id == generation)
                .values(lease_expires_at=func.now() - text("interval '1 hour'"))
            )
            await s.commit()

        await RecoveryService(SessionFactory, stale_event_seconds=0).sweep()
        await EventConsumer(SessionFactory, service()).drain()

        assert await status_of(generation) == ConceptStatus.COMPLETED.value
        assert await concept_count(generation) > 0

    def test_lease_outlasts_a_realistic_run(self):
        assert LEASE_SECONDS >= 120, (
            "a lease shorter than a slow LLM call would let a live worker's "
            "row be stolen mid-run"
        )
