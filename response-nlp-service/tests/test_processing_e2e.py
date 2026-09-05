"""End-to-end: create generation -> POST /process -> concepts in PostgreSQL.

Uses MockLLMProvider, so the whole chain runs with no API key and no network,
and asserts against the database rather than only the HTTP response.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, func, select

from app.api.deps import get_llm_provider
from app.db.models import Concept, ConceptStatus, Generation, GenerationConcept
from app.db.models import OutboxEvent
from app.db.session import SessionFactory
from app.llm import MockLLMProvider
from app.llm.base import LLMProviderError
from app.repositories import EXTRACTION_METHOD, EXTRACTION_VERSION
from app.services.concept_processing_service import (
    ConceptProcessingService,
    ProcessingOutcome,
)

pytestmark = pytest.mark.integration

RESPONSE_TEXT = (
    "Transformers use self-attention to model relationships between tokens. "
    "The encoder creates contextual representations."
)


@pytest.fixture
def app_with_mock(app):
    """Force the mock provider regardless of environment configuration."""
    app.dependency_overrides[get_llm_provider] = lambda: MockLLMProvider()
    yield app
    app.dependency_overrides.clear()


@pytest.fixture
async def client(app_with_mock):
    from httpx import ASGITransport, AsyncClient

    async with AsyncClient(
        transport=ASGITransport(app=app_with_mock), base_url="http://test"
    ) as ac:
        yield ac


@pytest.fixture
async def generation() -> Generation:
    """A committed generation, since the service uses its own sessions.

    Cleaned up afterwards; generation_concepts and response_processing go with
    it via ON DELETE CASCADE.
    """
    gen_id = uuid.uuid4()
    async with SessionFactory() as session:
        session.add(
            Generation(
                generation_id=gen_id,
                session_id=uuid.uuid4(),
                full_response=RESPONSE_TEXT,
                user_query="How does a Transformer work?",
                depth=0,
                model="openai/gpt-oss-120b",
                prompt_version="explain@v3",
            )
        )
        await session.commit()

    yield gen_id

    async with SessionFactory() as session:
        obj = await session.get(Generation, gen_id)
        if obj is not None:
            await session.delete(obj)
        # See above: outbox events do not cascade and must be purged explicitly.
        await session.execute(
            delete(OutboxEvent).where(OutboxEvent.aggregate_id == gen_id)
        )
        await session.commit()


async def db_concepts(generation_id: uuid.UUID) -> list[tuple]:
    async with SessionFactory() as session:
        return (
            await session.execute(
                select(
                    Concept.canonical_name,
                    Concept.concept_type,
                    GenerationConcept.relevance_score,
                    GenerationConcept.start_position,
                    GenerationConcept.end_position,
                    GenerationConcept.extraction_method,
                    GenerationConcept.extraction_version,
                )
                .join(Concept, Concept.concept_id == GenerationConcept.concept_id)
                .where(GenerationConcept.generation_id == generation_id)
                .order_by(GenerationConcept.start_position)
            )
        ).all()


# --- the required end-to-end flow ---------------------------------------


class TestEndToEnd:
    async def test_full_pipeline_writes_concepts_to_postgres(self, client, generation):
        resp = await client.post(f"/process/{generation}")
        assert resp.status_code == 200

        body = resp.json()
        assert body["generation_id"] == str(generation)
        assert body["status"] == "completed"
        assert body["outcome"] == "completed"
        assert body["candidates_extracted"] > 0
        assert body["links_written"] > 0

        rows = await db_concepts(generation)
        names = {r[0] for r in rows}
        assert {"Transformer", "Self-Attention", "Token", "Encoder"} <= names

    async def test_extraction_metadata_is_persisted(self, client, generation):
        await client.post(f"/process/{generation}")
        rows = await db_concepts(generation)
        assert all(r[5] == EXTRACTION_METHOD for r in rows)
        assert all(r[6] == EXTRACTION_VERSION for r in rows)

    async def test_character_positions_are_persisted(self, client, generation):
        await client.post(f"/process/{generation}")
        rows = await db_concepts(generation)
        transformer = next(r for r in rows if r[0] == "Transformer")
        start, end = transformer[3], transformer[4]
        assert RESPONSE_TEXT[start:end] == "Transformers"

    async def test_relevance_scores_are_persisted(self, client, generation):
        await client.post(f"/process/{generation}")
        rows = await db_concepts(generation)
        assert all(0.0 <= r[2] <= 1.0 for r in rows)


# --- processing state ----------------------------------------------------


class TestProcessingState:
    async def test_status_becomes_completed(self, client, generation):
        await client.post(f"/process/{generation}")

        resp = await client.get(f"/processing/{generation}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["concept_status"] == ConceptStatus.COMPLETED.value
        assert body["attempt_count"] == 1
        assert body["started_at"] is not None
        assert body["completed_at"] is not None
        assert body["last_error"] is None

    async def test_status_is_404_before_any_processing(self, client, generation):
        assert (await client.get(f"/processing/{generation}")).status_code == 404

    async def test_attempt_count_increments_on_reprocess(self, client, generation):
        await client.post(f"/process/{generation}")
        await client.post(f"/process/{generation}?force=true")

        body = (await client.get(f"/processing/{generation}")).json()
        assert body["attempt_count"] == 2

    async def test_failure_is_recorded_and_survives_rollback(self, generation):
        """The failure note must outlive the rollback of the work that failed."""

        class Exploding:
            async def validate_concepts(self, response, candidates, topic=None):
                raise LLMProviderError("provider exploded")

        service = ConceptProcessingService(SessionFactory, Exploding())
        report = await service.process_generation(generation)

        assert report.outcome == ProcessingOutcome.FAILED
        async with SessionFactory() as session:
            from app.db.models import ResponseProcessing

            row = await session.get(ResponseProcessing, generation)
            assert row.concept_status == ConceptStatus.FAILED.value
            assert "provider exploded" in row.last_error
            assert row.completed_at is None

    async def test_a_transient_failure_recovers_within_one_call(self, generation):
        """Batch 7 changed this: retry_async now absorbs a transient failure.

        This previously asserted the first call returns FAILED, which was true
        before the provider call was wrapped in a retry. A single transient
        blip no longer surfaces to the caller at all — which is the point.
        """
        from app.core.retry import RetryPolicy

        class Flaky:
            def __init__(self):
                self.calls = 0

            async def validate_concepts(self, response, candidates, topic=None):
                self.calls += 1
                if self.calls == 1:
                    raise LLMProviderError("transient")
                return await MockLLMProvider().validate_concepts(response, candidates)

        provider = Flaky()
        service = ConceptProcessingService(
            SessionFactory, provider, retry_policy=RetryPolicy(base_delay=0.01)
        )
        report = await service.process_generation(generation)

        assert report.outcome == ProcessingOutcome.COMPLETED
        assert provider.calls == 2, "the retry should have happened inside one call"

    async def test_a_failed_generation_can_be_retried(self, generation):
        """A failure that outlasts the retry budget still leaves a claimable row."""
        from app.core.retry import RetryPolicy

        class Persistent:
            def __init__(self):
                self.calls = 0
                self.broken = True

            async def validate_concepts(self, response, candidates, topic=None):
                self.calls += 1
                if self.broken:
                    raise LLMProviderError("provider down")
                return await MockLLMProvider().validate_concepts(response, candidates)

        provider = Persistent()
        service = ConceptProcessingService(
            SessionFactory, provider, retry_policy=RetryPolicy(
                max_attempts=2, base_delay=0.01
            )
        )

        first = await service.process_generation(generation)
        assert first.outcome == ProcessingOutcome.FAILED
        assert provider.calls == 2, "retry budget should have been spent"

        # `failed` is claimable again — no force needed.
        provider.broken = False
        second = await service.process_generation(generation)
        assert second.outcome == ProcessingOutcome.COMPLETED


# --- idempotency ---------------------------------------------------------


class TestIdempotency:
    async def test_second_call_does_no_work(self, client, generation):
        first = (await client.post(f"/process/{generation}")).json()
        second = (await client.post(f"/process/{generation}")).json()

        assert first["outcome"] == "completed"
        assert second["outcome"] == "already_completed"
        assert second["links_written"] == 0

    async def test_second_call_does_not_duplicate_rows(self, client, generation):
        await client.post(f"/process/{generation}")
        before = len(await db_concepts(generation))

        for _ in range(3):
            await client.post(f"/process/{generation}")

        assert len(await db_concepts(generation)) == before

    async def test_second_call_does_not_invoke_the_llm(self, generation):
        class Counting:
            def __init__(self):
                self.calls = 0

            async def validate_concepts(self, response, candidates, topic=None):
                self.calls += 1
                return await MockLLMProvider().validate_concepts(response, candidates)

        provider = Counting()
        service = ConceptProcessingService(SessionFactory, provider)

        await service.process_generation(generation)
        await service.process_generation(generation)

        assert provider.calls == 1, "completed generation must not re-run the LLM"

    async def test_force_reprocesses_without_duplicating(self, client, generation):
        await client.post(f"/process/{generation}")
        before = await db_concepts(generation)

        resp = await client.post(f"/process/{generation}?force=true")
        assert resp.json()["outcome"] == "completed"
        assert resp.json()["concepts_created"] == 0  # all reused

        after = await db_concepts(generation)
        assert len(after) == len(before)


# --- concepts endpoint ---------------------------------------------------


class TestConceptsEndpoint:
    async def test_returns_persisted_concepts(self, client, generation):
        await client.post(f"/process/{generation}")

        resp = await client.get(f"/generations/{generation}/concepts")
        assert resp.status_code == 200
        body = resp.json()

        assert body["generation_id"] == str(generation)
        assert body["status"] == "completed"
        assert body["count"] > 0
        assert {"Transformer", "Self-Attention", "Encoder"} <= {
            c["canonical_name"] for c in body["concepts"]
        }

    async def test_includes_spans_and_scores(self, client, generation):
        await client.post(f"/process/{generation}")
        concepts = (await client.get(f"/generations/{generation}/concepts")).json()[
            "concepts"
        ]
        one = next(c for c in concepts if c["canonical_name"] == "Transformer")
        assert one["start_position"] == 0
        assert one["end_position"] == 12
        assert one["relevance_score"] is not None
        assert one["extraction_method"] == EXTRACTION_METHOD

    async def test_empty_before_processing_is_not_a_404(self, client, generation):
        """No concepts is a valid state, not a missing resource."""
        resp = await client.get(f"/generations/{generation}/concepts")
        assert resp.status_code == 200
        assert resp.json()["count"] == 0
        assert resp.json()["status"] is None


# --- errors --------------------------------------------------------------


class TestErrors:
    async def test_unknown_generation_is_404(self, client):
        resp = await client.post(f"/process/{uuid.uuid4()}")
        assert resp.status_code == 404

    async def test_malformed_uuid_is_422(self, client):
        assert (await client.post("/process/not-a-uuid")).status_code == 422

    async def test_concurrent_claim_is_rejected(self, generation):
        """Only one caller may hold a generation at a time."""
        from app.repositories.processing import ProcessingRepository

        async with SessionFactory() as session:
            repo = ProcessingRepository(session)
            await repo.ensure_row(generation)
            assert await repo.claim(generation) is not None
            await session.commit()

        # A second claim, while the first is still 'processing', must fail.
        async with SessionFactory() as session:
            assert await ProcessingRepository(session).claim(generation) is None

        service = ConceptProcessingService(SessionFactory, MockLLMProvider())
        assert (await service.process_generation(generation)).outcome == (
            ProcessingOutcome.LOCKED
        )
