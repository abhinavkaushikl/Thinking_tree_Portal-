"""THE CRITICAL TEST.

Every new generation — root, child, grandchild, every branch — must
automatically trigger NLP processing, with no special handling for the root.

    NEW generation_id -> response.created -> NLP processing

Nothing here calls POST /process. Generations are inserted; everything after
that must happen on its own.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, func, select

from app.db.models import (
    ConceptStatus,
    Generation,
    GenerationConcept,
    OutboxEvent,
    OutboxStatus,
)
from app.db.models.response_processing import ResponseProcessing
from app.db.session import SessionFactory
from app.events import EventConsumer, ResponseCreatedHandler
from app.llm import MockLLMProvider
from app.schemas.events import ResponseCreatedEvent
from app.services.concept_processing_service import ConceptProcessingService

pytestmark = pytest.mark.integration

TEXTS = {
    "root": "Transformers use self-attention to model relationships between tokens.",
    "child": "The encoder creates contextual representations from embeddings.",
    "grandchild": "Gradient descent optimization trains the neural network.",
}


@pytest.fixture
def consumer() -> EventConsumer:
    return EventConsumer(
        SessionFactory,
        ConceptProcessingService(SessionFactory, MockLLMProvider()),
        poll_interval=0.01,
    )


@pytest.fixture
async def tracker():
    """Creates generations and cleans them up afterwards.

    Generations are committed, not rolled back, because the trigger and the
    consumer both operate across transactions — a rolled-back generation would
    have no event to deliver.
    """
    created: list[uuid.UUID] = []
    session_id = uuid.uuid4()

    async def make(text: str, parent: uuid.UUID | None = None, depth: int = 0):
        gen_id = uuid.uuid4()
        async with SessionFactory() as session:
            session.add(
                Generation(
                    generation_id=gen_id,
                    session_id=session_id,
                    parent_generation_id=parent,
                    depth=depth,
                    user_query="q",
                    full_response=text,
                    model="openai/gpt-oss-120b",
                    prompt_version="explain@v3",
                )
            )
            await session.commit()
        created.append(gen_id)
        return gen_id

    make.session_id = session_id  # type: ignore[attr-defined]
    yield make

    async with SessionFactory() as session:
        for gen_id in reversed(created):
            obj = await session.get(Generation, gen_id)
            if obj is not None:
                await session.delete(obj)
        await session.commit()


async def status_of(generation_id: uuid.UUID) -> str | None:
    async with SessionFactory() as session:
        row = await session.get(ResponseProcessing, generation_id)
        return row.concept_status if row else None


async def concept_count(generation_id: uuid.UUID) -> int:
    async with SessionFactory() as session:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(GenerationConcept)
                .where(GenerationConcept.generation_id == generation_id)
            )
            or 0
        )


async def events_for(generation_id: uuid.UUID) -> list[OutboxEvent]:
    async with SessionFactory() as session:
        return list(
            (
                await session.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.aggregate_id == generation_id
                    )
                )
            ).all()
        )


# --- the event is emitted for EVERY generation ---------------------------


class TestEventEmission:
    async def test_root_emits_response_created(self, tracker):
        g = await tracker(TEXTS["root"])
        events = await events_for(g)
        assert len(events) == 1
        assert events[0].event_type == "response.created"
        assert events[0].payload["parent_generation_id"] is None

    async def test_child_emits_response_created(self, tracker):
        root = await tracker(TEXTS["root"])
        child = await tracker(TEXTS["child"], parent=root, depth=1)

        events = await events_for(child)
        assert len(events) == 1
        assert events[0].payload["parent_generation_id"] == str(root)

    async def test_grandchild_emits_response_created(self, tracker):
        root = await tracker(TEXTS["root"])
        child = await tracker(TEXTS["child"], parent=root, depth=1)
        grandchild = await tracker(TEXTS["grandchild"], parent=child, depth=2)

        assert len(await events_for(grandchild)) == 1

    async def test_deeply_nested_generations_all_emit(self, tracker):
        """Depth 0 through 5 — no level is special."""
        parent = None
        ids = []
        for depth in range(6):
            parent = await tracker(TEXTS["root"], parent=parent, depth=depth)
            ids.append(parent)

        for gen_id in ids:
            assert len(await events_for(gen_id)) == 1, f"no event for {gen_id}"

    async def test_payload_contains_no_response_text(self, tracker):
        """The event carries identifiers only; the body is loaded from PG."""
        g = await tracker(TEXTS["root"])
        payload = (await events_for(g))[0].payload
        assert set(payload) == {
            "event_type",
            "event_id",
            "generation_id",
            "session_id",
            "parent_generation_id",
        }
        assert TEXTS["root"] not in str(payload)

    async def test_payload_parses_as_the_event_schema(self, tracker):
        g = await tracker(TEXTS["root"])
        event = ResponseCreatedEvent.from_payload((await events_for(g))[0].payload)
        assert event.generation_id == g
        assert event.event_type == "response.created"


# --- THE CRITICAL INTEGRATION TEST ---------------------------------------


class TestCriticalChain:
    async def test_root_child_grandchild_all_processed_automatically(
        self, tracker, consumer
    ):
        """Create G001 -> G002 -> G003, drain, assert all three completed.

        No POST /process anywhere. The only actions are three INSERTs.
        """
        g001 = await tracker(TEXTS["root"])
        g002 = await tracker(TEXTS["child"], parent=g001, depth=1)
        g003 = await tracker(TEXTS["grandchild"], parent=g002, depth=2)

        await consumer.drain()

        for name, gen_id in [("G001", g001), ("G002", g002), ("G003", g003)]:
            assert await status_of(gen_id) == ConceptStatus.COMPLETED.value, (
                f"{name} was not processed"
            )
            assert await concept_count(gen_id) > 0, f"{name} has no concepts"

    async def test_branches_each_trigger_independently(self, tracker, consumer):
        """G001 with three children; every child must process on its own."""
        g001 = await tracker(TEXTS["root"])
        children = [
            await tracker(TEXTS["child"], parent=g001, depth=1),
            await tracker(TEXTS["grandchild"], parent=g001, depth=1),
            await tracker(TEXTS["root"], parent=g001, depth=1),
        ]

        await consumer.drain()

        assert await status_of(g001) == ConceptStatus.COMPLETED.value
        for i, child in enumerate(children):
            assert await status_of(child) == ConceptStatus.COMPLETED.value, (
                f"branch {i} not processed"
            )
            assert await concept_count(child) > 0

    async def test_concepts_exist_for_every_generation_in_the_tree(
        self, tracker, consumer
    ):
        root = await tracker(TEXTS["root"])
        a = await tracker(TEXTS["child"], parent=root, depth=1)
        b = await tracker(TEXTS["grandchild"], parent=root, depth=1)
        deep = await tracker(TEXTS["root"], parent=a, depth=2)

        await consumer.drain()

        async with SessionFactory() as session:
            for gen_id in (root, a, b, deep):
                count = await session.scalar(
                    select(func.count())
                    .select_from(GenerationConcept)
                    .where(GenerationConcept.generation_id == gen_id)
                )
                assert count > 0, f"{gen_id} produced no concepts"

    async def test_events_are_marked_published(self, tracker, consumer):
        root = await tracker(TEXTS["root"])
        child = await tracker(TEXTS["child"], parent=root, depth=1)

        await consumer.drain()

        for gen_id in (root, child):
            events = await events_for(gen_id)
            assert all(e.status == OutboxStatus.PUBLISHED.value for e in events)
            assert all(e.published_at is not None for e in events)


# --- the critical rule: no special handling for the root -----------------


class TestNoRootSpecialCasing:
    def test_handler_never_reads_parent_generation_id(self):
        """Enforced by reading the executable source, not by trusting a comment.

        Comments and docstrings are stripped via AST first — they legitimately
        discuss parentage, and matching against raw text would make this test
        pass no matter what the code does. What remains is only statements that
        actually run. If a future edit adds a branch on parentage or depth,
        this fails.
        """
        import ast
        import inspect

        tree = ast.parse(inspect.getsource(ResponseCreatedHandler))

        # Drop every docstring; comments are already absent from the AST.
        for node in ast.walk(tree):
            if isinstance(
                node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)
            ):
                body = node.body
                if (
                    body
                    and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)
                ):
                    node.body = body[1:] or [ast.Pass()]

        executable = ast.unparse(tree)

        for forbidden in ("parent_generation_id", "depth", "is_root"):
            assert forbidden not in executable, (
                f"handler logic references {forbidden!r}; roots and children "
                f"must take an identical path"
            )

    def test_that_guard_actually_catches_a_violation(self):
        """Proves the previous test is not vacuous.

        A stripped sample that *does* branch on parentage must be detected —
        otherwise the guard could pass while the invariant is broken.
        """
        import ast

        violating = ast.parse(
            "class H:\n"
            '    """A docstring mentioning parent_generation_id and depth."""\n'
            "    async def handle(self, event):\n"
            "        if event.parent_generation_id is None:\n"
            "            return None\n"
        )
        for node in ast.walk(violating):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = node.body
                if (
                    body
                    and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)
                ):
                    node.body = body[1:] or [ast.Pass()]

        assert "parent_generation_id" in ast.unparse(violating)

    async def test_root_and_child_take_the_same_path(self, tracker, consumer):
        """Identical text at different depths must give identical results."""
        root = await tracker(TEXTS["root"])
        child = await tracker(TEXTS["root"], parent=root, depth=1)

        await consumer.drain()

        assert await status_of(root) == await status_of(child)
        assert await concept_count(root) == await concept_count(child)

    async def test_a_root_with_no_children_still_processes(self, tracker, consumer):
        g = await tracker(TEXTS["root"])
        await consumer.drain()
        assert await status_of(g) == ConceptStatus.COMPLETED.value

    async def test_an_orphan_child_processes(self, tracker, consumer):
        """A child whose parent was never processed still processes itself.

        Processing has no dependency on lineage; a gap upstream must not stall
        a generation downstream.
        """
        root = await tracker(TEXTS["root"])

        # Publish the root's event without handling it, so only the root is
        # left unprocessed.
        async with SessionFactory() as session:
            from app.repositories.outbox import OutboxRepository

            for event in await OutboxRepository(session).for_aggregate(root):
                await OutboxRepository(session).mark_published(event.event_id)
            await session.commit()

        child = await tracker(TEXTS["child"], parent=root, depth=1)
        await consumer.drain()

        assert await status_of(root) is None
        assert await status_of(child) == ConceptStatus.COMPLETED.value


# --- outbox durability ---------------------------------------------------


class TestOutboxDurability:
    async def test_event_and_generation_share_a_transaction(self):
        """A rolled-back generation must leave no event behind."""
        gen_id = uuid.uuid4()
        async with SessionFactory() as session:
            session.add(
                Generation(
                    generation_id=gen_id,
                    session_id=uuid.uuid4(),
                    full_response="rolled back",
                    depth=0,
                    model="m",
                    prompt_version="v",
                )
            )
            await session.flush()
            assert len(await events_for(gen_id)) == 0  # not visible yet
            await session.rollback()

        assert await events_for(gen_id) == []

    async def test_a_failing_handler_leaves_the_event_retryable(self, tracker):
        class Boom:
            async def validate_concepts(self, response, candidates, topic=None):
                raise RuntimeError("provider down")

        gen = await tracker(TEXTS["root"])
        failing = EventConsumer(
            SessionFactory, ConceptProcessingService(SessionFactory, Boom())
        )
        await failing.drain_once()

        events = await events_for(gen)
        assert events[0].status == OutboxStatus.FAILED.value
        assert events[0].attempt_count == 1
        assert "provider down" in events[0].last_error

    async def test_a_retry_after_failure_succeeds(self, tracker, consumer):
        class Boom:
            async def validate_concepts(self, response, candidates, topic=None):
                raise RuntimeError("transient")

        gen = await tracker(TEXTS["root"])
        await EventConsumer(
            SessionFactory, ConceptProcessingService(SessionFactory, Boom())
        ).drain_once()
        assert (await events_for(gen))[0].status == OutboxStatus.FAILED.value

        # Clear the backoff so the retry is claimable now.
        async with SessionFactory() as session:
            from sqlalchemy import update

            await session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.aggregate_id == gen)
                .values(available_at=func.now())
            )
            await session.commit()

        await consumer.drain()
        assert (await events_for(gen))[0].status == OutboxStatus.PUBLISHED.value
        assert await status_of(gen) == ConceptStatus.COMPLETED.value

    async def test_delivery_is_idempotent(self, tracker, consumer):
        """Re-delivering an event must not duplicate concepts."""
        gen = await tracker(TEXTS["root"])
        await consumer.drain()
        before = await concept_count(gen)

        async with SessionFactory() as session:
            from sqlalchemy import update

            await session.execute(
                update(OutboxEvent)
                .where(OutboxEvent.aggregate_id == gen)
                .values(
                    status=OutboxStatus.PENDING.value,
                    attempt_count=0,
                    available_at=func.now(),
                )
            )
            await session.commit()

        await consumer.drain()
        assert await concept_count(gen) == before

    async def test_unroutable_events_are_not_retried_forever(self):
        from app.repositories.outbox import OutboxRepository

        agg = uuid.uuid4()
        async with SessionFactory() as session:
            await OutboxRepository(session).enqueue("some.other.event", agg, {"a": 1})
            await session.commit()

        consumer = EventConsumer(
            SessionFactory, ConceptProcessingService(SessionFactory, MockLLMProvider())
        )
        await consumer.drain_once()

        events = await events_for(agg)
        assert events[0].status == OutboxStatus.PUBLISHED.value
        assert consumer.stats.unroutable == 1

        async with SessionFactory() as session:
            row = await session.get(OutboxEvent, events[0].event_id)
            await session.delete(row)
            await session.commit()
