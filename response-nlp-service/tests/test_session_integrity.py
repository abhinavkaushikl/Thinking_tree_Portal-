"""session_id integrity across the tree and the pipeline.

A session is the unit a user actually experiences — one exploration journey.
Every generation in a tree must carry the same session_id, and the pipeline must
preserve it end to end.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError, InternalError

from app.db.models import Generation, GenerationConcept, OutboxEvent
from app.db.session import SessionFactory
from app.events import EventConsumer
from app.llm import MockLLMProvider
from app.schemas.events import ResponseCreatedEvent
from app.services.concept_processing_service import ConceptProcessingService

pytestmark = pytest.mark.integration

TEXT = "Transformers use self-attention to model relationships between tokens."


@pytest.fixture
def consumer() -> EventConsumer:
    return EventConsumer(
        SessionFactory,
        ConceptProcessingService(SessionFactory, MockLLMProvider()),
        poll_interval=0.01,
    )


@pytest.fixture
async def tree():
    """Builds generations and cleans them up."""
    created: list[uuid.UUID] = []

    async def make(session_id, parent=None, text=TEXT, depth=None):
        gen_id = uuid.uuid4()
        async with SessionFactory() as s:
            s.add(
                Generation(
                    generation_id=gen_id,
                    session_id=session_id,
                    parent_generation_id=parent,
                    depth=depth if depth is not None else (0 if parent is None else 1),
                    user_query="q",
                    full_response=text,
                    model="m",
                    prompt_version="v",
                )
            )
            await s.commit()
        created.append(gen_id)
        return gen_id

    yield make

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


# --- the invariant -------------------------------------------------------


class TestSessionIntegrity:
    async def test_child_cannot_belong_to_another_session(self, tree):
        """The bug this trigger exists to prevent: a tree split in two."""
        session_a, session_b = uuid.uuid4(), uuid.uuid4()
        root = await tree(session_a)

        with pytest.raises((IntegrityError, InternalError)) as exc:
            await tree(session_b, parent=root)
        assert "same session as its parent" in str(exc.value)

    async def test_grandchild_cannot_drift_session(self, tree):
        session_a, session_b = uuid.uuid4(), uuid.uuid4()
        root = await tree(session_a)
        child = await tree(session_a, parent=root)

        with pytest.raises((IntegrityError, InternalError)):
            await tree(session_b, parent=child)

    async def test_depth_is_derived_not_trusted(self, tree):
        """A client-supplied depth is a denormalised copy that can be wrong."""
        session_id = uuid.uuid4()
        root = await tree(session_id)
        child = await tree(session_id, parent=root, depth=7)
        grandchild = await tree(session_id, parent=child, depth=99)

        async with SessionFactory() as s:
            assert (await s.get(Generation, child)).depth == 1
            assert (await s.get(Generation, grandchild)).depth == 2

    async def test_whole_tree_shares_one_session_id(self, tree):
        session_id = uuid.uuid4()
        root = await tree(session_id)
        a = await tree(session_id, parent=root)
        b = await tree(session_id, parent=root)
        deep = await tree(session_id, parent=a)

        async with SessionFactory() as s:
            rows = (
                await s.scalars(
                    select(Generation.session_id).where(
                        Generation.generation_id.in_([root, a, b, deep])
                    )
                )
            ).all()
        assert set(rows) == {session_id}

    async def test_parent_must_exist(self, tree):
        with pytest.raises((IntegrityError, InternalError)):
            await tree(uuid.uuid4(), parent=uuid.uuid4())


# --- session_id through the pipeline -------------------------------------


class TestSessionThroughPipeline:
    async def test_event_payload_carries_the_session_id(self, tree):
        session_id = uuid.uuid4()
        root = await tree(session_id)
        child = await tree(session_id, parent=root)

        async with SessionFactory() as s:
            events = (
                await s.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.aggregate_id.in_([root, child])
                    )
                )
            ).all()

        assert len(events) == 2
        for event in events:
            parsed = ResponseCreatedEvent.from_payload(event.payload)
            assert parsed.session_id == session_id

    async def test_concepts_are_reachable_by_session(self, tree, consumer):
        """The query that makes session_id useful downstream.

        generation_concepts has no session_id column — deliberately. It is
        reachable through generations in one join, and duplicating it would
        create a second copy that can disagree with the first.
        """
        session_id = uuid.uuid4()
        root = await tree(session_id)
        child = await tree(session_id, parent=root, text="The encoder creates embeddings.")

        await consumer.drain()

        async with SessionFactory() as s:
            count = await s.scalar(
                select(func.count())
                .select_from(GenerationConcept)
                .join(
                    Generation,
                    Generation.generation_id == GenerationConcept.generation_id,
                )
                .where(Generation.session_id == session_id)
            )
        assert count > 0

    async def test_concepts_are_shared_across_sessions_by_design(self, tree, consumer):
        """concepts is canonical vocabulary, NOT session-scoped.

        Two sessions mentioning "Transformer" must resolve to one concept row.
        Scoping concepts per session would defeat the whole point of a
        canonical vocabulary.
        """
        from app.db.models import Concept

        s1, s2 = uuid.uuid4(), uuid.uuid4()
        g1 = await tree(s1)
        g2 = await tree(s2)
        await consumer.drain()

        async with SessionFactory() as s:
            rows = (
                await s.execute(
                    select(Concept.concept_id)
                    .join(
                        GenerationConcept,
                        GenerationConcept.concept_id == Concept.concept_id,
                    )
                    .where(GenerationConcept.generation_id.in_([g1, g2]))
                    .where(Concept.canonical_name == "Transformer")
                    .distinct()
                )
            ).all()

        assert len(rows) == 1, "the same concept must be one row across sessions"

    async def test_every_generation_in_a_session_gets_processed(self, tree, consumer):
        """Session-wide completeness, not just per-generation."""
        from app.db.models.response_processing import ResponseProcessing

        session_id = uuid.uuid4()
        root = await tree(session_id)
        kids = [await tree(session_id, parent=root) for _ in range(3)]

        await consumer.drain()

        async with SessionFactory() as s:
            processed = (
                await s.scalars(
                    select(ResponseProcessing.concept_status)
                    .join(
                        Generation,
                        Generation.generation_id == ResponseProcessing.generation_id,
                    )
                    .where(Generation.session_id == session_id)
                )
            ).all()

        assert len(processed) == 4
        assert set(processed) == {"completed"}
