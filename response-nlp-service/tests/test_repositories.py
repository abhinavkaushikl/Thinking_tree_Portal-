"""Repository behaviour against a real database."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.db.models import ConceptStatus, Generation, ResponseProcessing
from app.repositories import GenerationRepository, ProcessingRepository

pytestmark = pytest.mark.integration


async def _make_generation(session, session_id, **overrides) -> Generation:
    gen = Generation(
        session_id=session_id,
        full_response=overrides.pop("full_response", "A Transformer uses Attention."),
        user_query=overrides.pop("user_query", "How does a Transformer work?"),
        depth=overrides.pop("depth", 0),
        model="openai/gpt-oss-120b",
        prompt_version="explain@v3",
        **overrides,
    )
    session.add(gen)
    await session.flush()
    return gen


# --- get_generation ------------------------------------------------------


async def test_get_generation_returns_the_row(session, sample_session_id):
    created = await _make_generation(session, sample_session_id)
    found = await GenerationRepository(session).get_generation(created.generation_id)

    assert found is not None
    assert found.generation_id == created.generation_id
    assert found.full_response == "A Transformer uses Attention."
    assert found.depth == 0
    assert found.parent_generation_id is None


async def test_get_generation_returns_none_when_absent(session):
    repo = GenerationRepository(session)
    assert await repo.get_generation(uuid.uuid4()) is None


async def test_server_defaults_are_applied(session, sample_session_id):
    """generation_id and created_at come from the database, not Python."""
    gen = await _make_generation(session, sample_session_id)
    await session.refresh(gen)
    assert isinstance(gen.generation_id, uuid.UUID)
    assert gen.created_at is not None
    assert gen.meta == {}


# --- the tree ------------------------------------------------------------


async def test_parent_child_link(session, sample_session_id):
    root = await _make_generation(session, sample_session_id)
    child = await _make_generation(
        session, sample_session_id, parent_generation_id=root.generation_id, depth=1
    )

    repo = GenerationRepository(session)
    children = await repo.get_children(root.generation_id)

    assert [c.generation_id for c in children] == [child.generation_id]
    assert await repo.get_root(sample_session_id) == root


async def test_root_must_have_depth_zero(session, sample_session_id):
    """The root_iff_depth_zero CHECK is enforced by the database."""
    with pytest.raises(IntegrityError):
        await _make_generation(session, sample_session_id, depth=3)


async def test_depth_is_derived_when_not_supplied(session, sample_session_id):
    """The intended usage: never pass depth. The tree already knows it.

    generations_enforce_tree derives it on INSERT, and eager_defaults on the
    mapper makes the INSERT use RETURNING so the ORM sees the derived value
    instead of keeping a stale copy.
    """
    root = Generation(
        session_id=sample_session_id,
        full_response="root",
        user_query="q",
        model="m",
        prompt_version="v",
    )
    session.add(root)
    await session.flush()

    child = Generation(
        session_id=sample_session_id,
        parent_generation_id=root.generation_id,
        full_response="child",
        user_query="q",
        model="m",
        prompt_version="v",
    )
    session.add(child)
    await session.flush()

    grandchild = Generation(
        session_id=sample_session_id,
        parent_generation_id=child.generation_id,
        full_response="grandchild",
        user_query="q",
        model="m",
        prompt_version="v",
    )
    session.add(grandchild)
    await session.flush()

    assert (root.depth, child.depth, grandchild.depth) == (0, 1, 2)


async def test_a_supplied_depth_is_overridden_in_the_database(
    session, sample_session_id
):
    """A wrong client depth is corrected, not rejected.

    This previously asserted an IntegrityError, when only the
    root_iff_depth_zero CHECK stood behind it. The trigger now derives depth
    BEFORE that CHECK runs, so the insert succeeds with the right value —
    depth is a property of the tree, not client data.

    Note the refresh: when the ORM supplies a column explicitly, SQLAlchemy
    does not fetch it back, so the in-memory object keeps the value it sent
    until refreshed. That is the argument for not passing depth at all.
    """
    root = await _make_generation(session, sample_session_id)

    for claimed in (0, 7, 99):
        child = Generation(
            session_id=sample_session_id,
            parent_generation_id=root.generation_id,
            depth=claimed,
            full_response="child",
            user_query="q",
            model="m",
            prompt_version="v",
        )
        session.add(child)
        await session.flush()
        await session.refresh(child)
        assert child.depth == 1, f"claimed depth {claimed} was not corrected"


async def test_blank_response_is_rejected(session, sample_session_id):
    with pytest.raises(IntegrityError):
        await _make_generation(session, sample_session_id, full_response="   ")


# --- get_processing_status ----------------------------------------------


async def test_get_processing_status_returns_none_when_never_enqueued(
    session, sample_session_id
):
    gen = await _make_generation(session, sample_session_id)
    repo = ProcessingRepository(session)
    assert await repo.get_processing_status(gen.generation_id) is None


async def test_get_processing_status_returns_the_row(session, sample_session_id):
    gen = await _make_generation(session, sample_session_id)
    session.add(ResponseProcessing(generation_id=gen.generation_id))
    await session.flush()

    status = await ProcessingRepository(session).get_processing_status(
        gen.generation_id
    )
    assert status is not None
    assert status.concept_status == ConceptStatus.PENDING.value
    assert status.attempt_count == 0
    assert status.last_error is None


async def test_invalid_status_is_rejected(session, sample_session_id):
    gen = await _make_generation(session, sample_session_id)
    session.add(
        ResponseProcessing(generation_id=gen.generation_id, concept_status="bogus")
    )
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_list_by_status(session, sample_session_id):
    gen = await _make_generation(session, sample_session_id)
    session.add(
        ResponseProcessing(
            generation_id=gen.generation_id,
            concept_status=ConceptStatus.PENDING.value,
        )
    )
    await session.flush()

    rows = await ProcessingRepository(session).list_by_status(ConceptStatus.PENDING)
    assert gen.generation_id in {r.generation_id for r in rows}
