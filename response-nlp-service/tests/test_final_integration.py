"""Batch 8 — full-system integration audit.

Exercises the complete flow end to end, over the exact tree shape the spec
requires, with no manual triggering anywhere.
"""

from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import delete, func, select, text, update

from app.db.models import (
    Concept,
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
from app.llm.base import LLMProviderError
from app.repositories.outbox import OutboxRepository
from app.repositories.processing import ProcessingRepository
from app.services.concept_processing_service import ConceptProcessingService
from app.services.recovery_service import RecoveryService

pytestmark = pytest.mark.integration

BODIES = [
    "Transformers use self-attention to model relationships between tokens.",
    "The encoder creates contextual representations from word embeddings.",
    "Gradient descent optimization trains the convolutional neural network.",
    "Supervised learning relies on backpropagation and labelled data.",
    "Distributed computing on a GPU accelerates deep learning workloads.",
    "Tokenization splits raw text into subword units for the model.",
]


def service(provider=None) -> ConceptProcessingService:
    from app.core.retry import RetryPolicy

    return ConceptProcessingService(
        SessionFactory, provider or MockLLMProvider(),
        retry_policy=RetryPolicy(max_attempts=2, base_delay=0.01, jitter=False),
    )


@pytest.fixture
def consumer():
    return EventConsumer(SessionFactory, service(), poll_interval=0.01)


@pytest.fixture
async def make():
    """Creates committed generations and tears them down afterwards."""
    created: list[uuid.UUID] = []

    async def _make(session_id, parent=None, body=BODIES[0]) -> uuid.UUID:
        gen_id = uuid.uuid4()
        async with SessionFactory() as s:
            s.add(
                Generation(
                    generation_id=gen_id,
                    session_id=session_id,
                    parent_generation_id=parent,
                    user_query="q",
                    full_response=body,
                    model="openai/gpt-oss-120b",
                    prompt_version="explain@v3",
                )
            )
            await s.commit()
        created.append(gen_id)
        return gen_id

    yield _make

    async with SessionFactory() as s:
        for gen_id in reversed(created):
            obj = await s.get(Generation, gen_id)
            if obj is not None:
                await s.delete(obj)
        # outbox_events has no FK to generations on purpose, so nothing
        # cascades — without this the events orphan and are drained by an
        # unrelated later test, which is where the suite's flakiness came from.
        await s.execute(
            delete(OutboxEvent).where(OutboxEvent.aggregate_id.in_(created))
        )
        await s.commit()


async def status_of(gen_id) -> str | None:
    async with SessionFactory() as s:
        row = await s.get(ResponseProcessing, gen_id)
        return row.concept_status if row else None


async def concepts_of(gen_id) -> list[str]:
    async with SessionFactory() as s:
        return list(
            (
                await s.scalars(
                    select(Concept.canonical_name)
                    .join(
                        GenerationConcept,
                        GenerationConcept.concept_id == Concept.concept_id,
                    )
                    .where(GenerationConcept.generation_id == gen_id)
                )
            ).all()
        )


# --- the complete flow ---------------------------------------------------


class TestCompleteFlow:
    async def test_every_stage_produces_its_artifact(self, make, consumer):
        """generation -> event -> NLP -> LLM -> concepts -> completed."""
        session_id = uuid.uuid4()
        gen = await make(session_id)

        # stage: event emitted by the trigger, in the generation's transaction
        async with SessionFactory() as s:
            events = await OutboxRepository(s).for_aggregate(gen)
        assert len(events) == 1
        assert events[0].event_type == "response.created"
        assert events[0].status == OutboxStatus.PENDING.value

        await consumer.drain()

        # stage: event delivered
        async with SessionFactory() as s:
            events = await OutboxRepository(s).for_aggregate(gen)
        assert events[0].status == OutboxStatus.PUBLISHED.value

        # stage: processing completed
        assert await status_of(gen) == ConceptStatus.COMPLETED.value

        # stage: concepts canonicalized and persisted
        names = await concepts_of(gen)
        assert {"Transformer", "Self-Attention", "Token"} <= set(names)

        # stage: mappings carry provenance and spans
        async with SessionFactory() as s:
            links = (
                await s.scalars(
                    select(GenerationConcept).where(
                        GenerationConcept.generation_id == gen
                    )
                )
            ).all()
        assert links
        for link in links:
            assert link.extraction_method.startswith("spacy+")
            assert link.extraction_version == "v1"
            assert 0.0 <= link.relevance_score <= 1.0

    async def test_spans_point_into_the_stored_response(self, make, consumer):
        session_id = uuid.uuid4()
        gen = await make(session_id)
        await consumer.drain()

        async with SessionFactory() as s:
            generation = await s.get(Generation, gen)
            links = (
                await s.scalars(
                    select(GenerationConcept).where(
                        GenerationConcept.generation_id == gen
                    )
                )
            ).all()

        for link in links:
            if link.start_position is None:
                continue
            surface = generation.full_response[
                link.start_position : link.end_position
            ]
            assert surface and surface == surface.strip()


# --- the required recursive tree -----------------------------------------


class TestRecursiveTree:
    """
        G001
         |-- G002
         |    `-- G004
         |         `-- G006
         `-- G003
              `-- G005
    """

    async def test_all_six_generations_process_automatically(self, make, consumer):
        session_id = uuid.uuid4()

        g001 = await make(session_id, body=BODIES[0])
        g002 = await make(session_id, parent=g001, body=BODIES[1])
        g003 = await make(session_id, parent=g001, body=BODIES[2])
        g004 = await make(session_id, parent=g002, body=BODIES[3])
        g005 = await make(session_id, parent=g003, body=BODIES[4])
        g006 = await make(session_id, parent=g004, body=BODIES[5])

        tree = {
            "G001": g001, "G002": g002, "G003": g003,
            "G004": g004, "G005": g005, "G006": g006,
        }

        await consumer.drain()

        for name, gen_id in tree.items():
            assert await status_of(gen_id) == ConceptStatus.COMPLETED.value, (
                f"{name} was not processed"
            )
            assert await concepts_of(gen_id), f"{name} produced no concepts"

    async def test_depths_are_derived_across_the_whole_tree(self, make):
        session_id = uuid.uuid4()
        g001 = await make(session_id)
        g002 = await make(session_id, parent=g001)
        g004 = await make(session_id, parent=g002)
        g006 = await make(session_id, parent=g004)

        async with SessionFactory() as s:
            depths = {
                str(g): (await s.get(Generation, g)).depth
                for g in (g001, g002, g004, g006)
            }
        assert sorted(depths.values()) == [0, 1, 2, 3]

    async def test_branches_do_not_interfere(self, make, consumer):
        """Siblings must produce their own concepts, not each other's."""
        session_id = uuid.uuid4()
        root = await make(session_id, body=BODIES[0])
        left = await make(session_id, parent=root, body=BODIES[1])
        right = await make(session_id, parent=root, body=BODIES[4])

        await consumer.drain()

        left_names, right_names = set(await concepts_of(left)), set(await concepts_of(right))
        assert "Encoder" in left_names
        assert "GPU" in right_names
        assert "GPU" not in left_names, "a sibling's concepts leaked across branches"
        assert "Encoder" not in right_names

    async def test_a_deep_chain_processes_every_level(self, make, consumer):
        session_id = uuid.uuid4()
        parent = None
        chain = []
        for i in range(8):
            parent = await make(session_id, parent=parent, body=BODIES[i % len(BODIES)])
            chain.append(parent)

        await consumer.drain()

        for depth, gen_id in enumerate(chain):
            assert await status_of(gen_id) == ConceptStatus.COMPLETED.value, (
                f"depth {depth} was not processed"
            )


# --- duplicate events ----------------------------------------------------


class TestDuplicateEvents:
    async def test_repeated_delivery_creates_no_duplicates(self, make, consumer):
        session_id = uuid.uuid4()
        gen = await make(session_id)

        async with SessionFactory() as s:
            repo = OutboxRepository(s)
            payload = {
                "event_type": "response.created",
                "event_id": str(uuid.uuid4()),
                "generation_id": str(gen),
                "session_id": str(session_id),
                "parent_generation_id": None,
            }
            for _ in range(4):
                await repo.enqueue("response.created", gen, dict(payload))
            await s.commit()

        await consumer.drain()
        baseline = await concepts_of(gen)

        # replay every event again
        async with SessionFactory() as s:
            await s.execute(
                update(OutboxEvent)
                .where(OutboxEvent.aggregate_id == gen)
                .values(status=OutboxStatus.PENDING.value, attempt_count=0)
            )
            await s.commit()
        await consumer.drain()

        assert sorted(await concepts_of(gen)) == sorted(baseline)

        async with SessionFactory() as s:
            records = await s.scalar(
                select(func.count())
                .select_from(ResponseProcessing)
                .where(ResponseProcessing.generation_id == gen)
            )
        assert records == 1

    async def test_concurrent_delivery_has_one_winner(self, make):
        session_id = uuid.uuid4()
        gen = await make(session_id)

        consumers = [
            EventConsumer(SessionFactory, service(), poll_interval=0.01)
            for _ in range(4)
        ]
        await asyncio.gather(*(c.drain() for c in consumers))

        assert await status_of(gen) == ConceptStatus.COMPLETED.value
        async with SessionFactory() as s:
            links = await s.scalar(
                select(func.count())
                .select_from(GenerationConcept)
                .where(GenerationConcept.generation_id == gen)
            )
        assert links == len(set(await concepts_of(gen)))


# --- failure recovery ----------------------------------------------------


class TestFailureRecovery:
    async def test_llm_failure_then_recovery(self, make, consumer):
        class Down:
            def __init__(self):
                self.broken = True

            async def validate_concepts(self, response, candidates, topic=None):
                if self.broken:
                    raise LLMProviderError("provider down")
                return await MockLLMProvider().validate_concepts(response, candidates)

        session_id = uuid.uuid4()
        gen = await make(session_id)

        provider = Down()
        await EventConsumer(SessionFactory, service(provider)).drain_once()
        assert await status_of(gen) == ConceptStatus.FAILED.value

        provider.broken = False
        async with SessionFactory() as s:
            await s.execute(
                update(OutboxEvent)
                .where(OutboxEvent.aggregate_id == gen)
                .values(available_at=func.now())
            )
            await s.commit()

        await EventConsumer(SessionFactory, service(provider)).drain()
        assert await status_of(gen) == ConceptStatus.COMPLETED.value
        assert await concepts_of(gen)

    async def test_worker_crash_is_recovered(self, make, consumer):
        """Lease expires -> sweeper reclaims -> next attempt completes."""
        session_id = uuid.uuid4()
        gen = await make(session_id)

        async with SessionFactory() as s:
            repo = ProcessingRepository(s)
            await repo.ensure_row(gen)
            await repo.claim(gen)  # worker takes it, then "dies"
            await s.execute(
                update(ResponseProcessing)
                .where(ResponseProcessing.generation_id == gen)
                .values(lease_expires_at=func.now() - text("interval '1 hour'"))
            )
            await s.commit()

        await RecoveryService(SessionFactory, stale_event_seconds=0).sweep()
        assert await status_of(gen) == ConceptStatus.FAILED.value

        await consumer.drain()
        assert await status_of(gen) == ConceptStatus.COMPLETED.value

    async def test_event_delivery_failure_is_retryable(self, make):
        class Broken:
            async def validate_concepts(self, response, candidates, topic=None):
                raise LLMProviderError("delivery target down")

        session_id = uuid.uuid4()
        gen = await make(session_id)

        await EventConsumer(SessionFactory, service(Broken())).drain_once()
        async with SessionFactory() as s:
            events = await OutboxRepository(s).for_aggregate(gen)
        assert events[0].status == OutboxStatus.FAILED.value
        assert events[0].attempt_count >= 1
        assert events[0].available_at is not None  # backoff scheduled

    async def test_redis_failure_does_not_stop_processing(self, make):
        from app.cache import RedisCache

        session_id = uuid.uuid4()
        gen = await make(session_id)
        dead = RedisCache(url="redis://127.0.0.1:1/0", socket_timeout=0.05)

        svc = ConceptProcessingService(SessionFactory, MockLLMProvider(), cache=dead)
        report = await svc.process_generation(gen)

        assert report.outcome.value == "completed"
        assert await concepts_of(gen)
        await dead.close()

    async def test_nothing_is_left_stuck_after_a_full_failure_cycle(
        self, make, consumer
    ):
        """The end-to-end durability claim."""
        class Down:
            async def validate_concepts(self, response, candidates, topic=None):
                raise LLMProviderError("down")

        session_id = uuid.uuid4()
        gens = [await make(session_id, body=BODIES[i]) for i in range(3)]

        await EventConsumer(SessionFactory, service(Down())).drain_once()
        async with SessionFactory() as s:
            await s.execute(
                update(OutboxEvent)
                .where(OutboxEvent.aggregate_id.in_(gens))
                .values(available_at=func.now())
            )
            await s.commit()

        await RecoveryService(SessionFactory, stale_event_seconds=0).sweep()
        await consumer.drain()

        for gen in gens:
            assert await status_of(gen) == ConceptStatus.COMPLETED.value


# --- data integrity ------------------------------------------------------


class TestDataIntegrity:
    async def test_deleting_a_root_cascades_the_subtree_but_spares_concepts(
        self, make, consumer
    ):
        session_id = uuid.uuid4()
        root = await make(session_id, body=BODIES[0])
        child = await make(session_id, parent=root, body=BODIES[1])
        await consumer.drain()

        assert await concepts_of(child)

        async with SessionFactory() as s:
            await s.delete(await s.get(Generation, root))
            await s.commit()

        async with SessionFactory() as s:
            assert await s.get(Generation, child) is None, "subtree should cascade"
            assert await s.get(ResponseProcessing, child) is None
            orphans = await s.scalar(
                select(func.count())
                .select_from(GenerationConcept)
                .where(GenerationConcept.generation_id.in_([root, child]))
            )
            assert orphans == 0, "mappings must not outlive their generation"
            # Shared vocabulary survives — it belongs to no single generation.
            survivors = await s.scalar(
                select(func.count())
                .select_from(Concept)
                .where(Concept.canonical_name == "Transformer")
            )
            assert survivors == 1

    async def test_no_duplicate_concepts_exist_globally(self):
        """The canonical-vocabulary guarantee, checked across the whole table."""
        async with SessionFactory() as s:
            dupes = (
                await s.execute(
                    select(func.lower(func.btrim(Concept.canonical_name)), func.count())
                    .group_by(func.lower(func.btrim(Concept.canonical_name)))
                    .having(func.count() > 1)
                )
            ).all()
        assert not dupes, f"duplicate concepts: {dupes}"

    async def test_no_duplicate_mappings_exist_globally(self):
        async with SessionFactory() as s:
            dupes = (
                await s.execute(
                    select(
                        GenerationConcept.generation_id,
                        GenerationConcept.concept_id,
                        func.count(),
                    )
                    .group_by(
                        GenerationConcept.generation_id, GenerationConcept.concept_id
                    )
                    .having(func.count() > 1)
                )
            ).all()
        assert not dupes

    async def test_no_orphaned_rows(self):
        async with SessionFactory() as s:
            orphan_links = await s.scalar(
                text(
                    "SELECT count(*) FROM generation_concepts gc "
                    "LEFT JOIN generations g USING (generation_id) "
                    "WHERE g.generation_id IS NULL"
                )
            )
            orphan_proc = await s.scalar(
                text(
                    "SELECT count(*) FROM response_processing rp "
                    "LEFT JOIN generations g USING (generation_id) "
                    "WHERE g.generation_id IS NULL"
                )
            )
        assert orphan_links == 0 and orphan_proc == 0
