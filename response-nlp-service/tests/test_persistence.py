"""Concept persistence, canonicalization, reuse and idempotency."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.db.models import Concept, Generation, GenerationConcept
from app.nlp import extract_candidates
from app.repositories import (
    EXTRACTION_METHOD,
    EXTRACTION_VERSION,
    ConceptRepository,
    GenerationConceptRepository,
)
from app.schemas.validation import (
    ConceptCandidate,
    ConceptType,
    ConceptValidationResult,
)
from app.services import ConceptPersistenceService, canonicalization_service

pytestmark = pytest.mark.integration

SPEC_CONCEPTS = ["Transformer", "Self-Attention", "Token", "Encoder"]


@pytest.fixture
def cname():
    """Factory for concept names unique to this test.

    `concepts` is canonical vocabulary shared by every generation, so it is
    never empty in a real database — and the demo script commits into the same
    one. Asserting `created is True` against a literal "Transformer" therefore
    depends on global emptiness, which is not a property this table has. Each
    test gets its own namespace instead, so reuse semantics are exercised
    without depending on what ran before.
    """
    # Letters only. A hex token would put digits in the name, and the
    # normalizer now treats a letter/digit mix as an identifier to preserve
    # verbatim (IC-0909, GPT-4) — which would stop these namespaced fixtures
    # exercising the hyphen/case collapsing they exist to test.
    token = "".join(chr(ord("a") + int(c, 16) % 26) for c in uuid.uuid4().hex[:10])

    def make(base: str) -> str:
        return f"{base}{token}"

    return make


async def make_generation(session, **kw) -> Generation:
    gen = Generation(
        session_id=kw.pop("session_id", uuid.uuid4()),
        full_response=kw.pop(
            "full_response",
            "Transformers use self-attention. The encoder emits tokens.",
        ),
        user_query="How does a Transformer work?",
        depth=0,
        model="openai/gpt-oss-120b",
        prompt_version="explain@v3",
        **kw,
    )
    session.add(gen)
    await session.flush()
    return gen


def validation_for(names: list[str], confidence: float = 0.95) -> ConceptValidationResult:
    return ConceptValidationResult(
        concepts=[
            ConceptCandidate(
                term=n,
                canonical_name=n,
                concept_type=ConceptType.TECHNICAL_CONCEPT,
                explorable=True,
                confidence=confidence,
                reason="test",
            )
            for n in names
        ]
    )


# --- canonicalization ----------------------------------------------------


class TestCanonicalization:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("transformers", "Transformer"),
            ("Transformer", "Transformer"),
            ("self attention", "Self-Attention"),
            ("Self-Attention", "Self-Attention"),
        ],
    )
    def test_spec_examples(self, raw, expected):
        assert canonicalization_service.canonicalize(raw).canonical_name == expected

    async def test_python_key_matches_the_database_expression(self, session):
        """The Python dedup key must equal what the unique index computes.

        Asserted against PostgreSQL rather than trusted: if these ever diverge,
        get_or_create silently starts creating duplicates.
        """
        for name in ["Transformer", "Self-Attention", "  Neural Network  ", "GPU"]:
            db_key = await session.scalar(
                select(func.lower(func.btrim(text(f"'{name}'"))))
            )
            assert canonicalization_service.dedup_key(name) == db_key

    def test_does_not_merge_distinct_concepts(self):
        a = canonicalization_service.canonicalize("self-attention")
        b = canonicalization_service.canonicalize("cross-attention")
        assert a.dedup_key != b.dedup_key


# --- 1. new concept ------------------------------------------------------


class TestNewConcept:
    async def test_creates_a_concept(self, session, cname):
        name = cname("Transformer")
        concept, created = await ConceptRepository(session).get_or_create_concept(
            name, "architecture"
        )
        assert created is True
        assert concept.canonical_name.lower() == name.lower()
        assert concept.concept_type == "architecture"
        assert isinstance(concept.concept_id, uuid.UUID)

    async def test_canonicalizes_on_the_way_in(self, session, cname):
        concept, _ = await ConceptRepository(session).get_or_create_concept(
            cname("transformers ").strip(), "architecture"
        )
        assert concept.canonical_name.startswith("Transformers")

    async def test_unknown_type_degrades_to_other(self, session, cname):
        """The CHECK constraint would reject a bad label; coercion prevents it."""
        concept, _ = await ConceptRepository(session).get_or_create_concept(
            cname("Widget"), "NOT A VALID TYPE"
        )
        assert concept.concept_type == "other"

    async def test_blank_name_is_rejected(self, session):
        with pytest.raises(ValueError):
            await ConceptRepository(session).get_or_create_concept("   ", "other")


# --- 2. existing concept reuse -------------------------------------------


class TestConceptReuse:
    async def test_second_call_reuses(self, session, cname):
        repo = ConceptRepository(session)
        name = cname("Transformer")
        first, created_1 = await repo.get_or_create_concept(name, "architecture")
        second, created_2 = await repo.get_or_create_concept(name, "architecture")

        assert created_1 is True and created_2 is False
        assert first.concept_id == second.concept_id

    @pytest.mark.parametrize(
        "vary",
        [str.lower, str.upper, lambda s: f"  {s}  ", lambda s: s.replace("-", " ")],
        ids=["lower", "upper", "padded", "unhyphenated"],
    )
    async def test_spelling_variants_reuse_one_row(self, session, cname, vary):
        repo = ConceptRepository(session)
        name = cname("Self-Attention")
        original, _ = await repo.get_or_create_concept(name, "technical_concept")
        again, created = await repo.get_or_create_concept(vary(name), "technical_concept")

        assert created is False
        assert again.concept_id == original.concept_id

    async def test_only_one_row_exists_afterwards(self, session, cname):
        repo = ConceptRepository(session)
        name = cname("Transformer")
        for variant in [name, name.lower(), name.upper(), f"  {name}  "]:
            await repo.get_or_create_concept(variant, "architecture")

        count = await session.scalar(
            select(func.count())
            .select_from(Concept)
            .where(func.lower(func.btrim(Concept.canonical_name)) == name.lower())
        )
        assert count == 1

    async def test_description_is_enriched_never_clobbered(self, session, cname):
        repo = ConceptRepository(session)
        name = cname("Transformer")
        await repo.get_or_create_concept(name, "architecture", description=None)
        filled, _ = await repo.get_or_create_concept(
            name, "architecture", description="A sequence model."
        )
        assert filled.description == "A sequence model."

        kept, _ = await repo.get_or_create_concept(
            name, "architecture", description="Something else."
        )
        assert kept.description == "A sequence model."


# --- 3. duplicate processing (idempotency) -------------------------------


class TestIdempotency:
    async def test_processing_twice_creates_no_duplicates(self, session, cname):
        gen = await make_generation(session)
        service = ConceptPersistenceService(session)
        validation = validation_for([cname(c) for c in SPEC_CONCEPTS])

        first = await service.persist(gen.generation_id, validation)
        second = await service.persist(gen.generation_id, validation)

        assert first.concepts_created == 4
        assert second.concepts_created == 0
        assert second.concepts_reused == 4
        assert (
            await GenerationConceptRepository(session).count_for_generation(
                gen.generation_id
            )
            == 4
        )

    async def test_reprocessing_refreshes_rather_than_appends(self, session):
        gen = await make_generation(session)
        service = ConceptPersistenceService(session)

        await service.persist(gen.generation_id, validation_for(["Transformer"], 0.80))
        await service.persist(gen.generation_id, validation_for(["Transformer"], 0.95))

        links = await GenerationConceptRepository(session).get_concepts_for_generation(
            gen.generation_id
        )
        assert len(links) == 1
        assert links[0].relevance_score == pytest.approx(0.95)

    async def test_duplicate_link_insert_is_an_upsert(self, session):
        gen = await make_generation(session)
        concept, _ = await ConceptRepository(session).get_or_create_concept(
            "Transformer", "architecture"
        )
        repo = GenerationConceptRepository(session)

        await repo.create_generation_concept(
            gen.generation_id, concept.concept_id, relevance_score=0.5
        )
        await repo.create_generation_concept(
            gen.generation_id, concept.concept_id, relevance_score=0.9
        )

        assert await repo.count_for_generation(gen.generation_id) == 1

    async def test_two_spellings_collapse_to_one_link(self, session):
        """"Transformer" and "transformers" must not produce two links."""
        gen = await make_generation(session)
        result = await ConceptPersistenceService(session).persist(
            gen.generation_id, validation_for(["Transformer", "transformers"])
        )
        assert result.links_written == 1


# --- 4. database uniqueness ----------------------------------------------


class TestDatabaseUniqueness:
    async def test_unique_index_rejects_a_raw_duplicate(self, session, cname):
        """The guarantee must live in the database, not only in the repository."""
        name = cname("Transformer")
        session.add(Concept(canonical_name=name, concept_type="architecture"))
        await session.flush()
        session.add(Concept(canonical_name=name.lower(), concept_type="architecture"))

        with pytest.raises(IntegrityError):
            await session.flush()

    async def test_composite_pk_rejects_a_raw_duplicate_link(self, session):
        gen = await make_generation(session)
        concept, _ = await ConceptRepository(session).get_or_create_concept(
            "Transformer", "architecture"
        )

        for _ in range(2):
            session.add(
                GenerationConcept(
                    generation_id=gen.generation_id,
                    concept_id=concept.concept_id,
                    extraction_method=EXTRACTION_METHOD,
                    extraction_version=EXTRACTION_VERSION,
                )
            )
        with pytest.raises(IntegrityError):
            await session.flush()

    async def test_link_requires_an_existing_generation(self, session):
        concept, _ = await ConceptRepository(session).get_or_create_concept(
            "Transformer", "architecture"
        )
        session.add(
            GenerationConcept(
                generation_id=uuid.uuid4(),  # no such generation
                concept_id=concept.concept_id,
                extraction_method=EXTRACTION_METHOD,
                extraction_version=EXTRACTION_VERSION,
            )
        )
        with pytest.raises(IntegrityError):
            await session.flush()


# --- 5. multiple generations sharing a concept ---------------------------


class TestSharedConcepts:
    async def test_one_concept_serves_many_generations(self, session, cname):
        service = ConceptPersistenceService(session)
        name = cname("Transformer")
        generations = [await make_generation(session) for _ in range(3)]

        for gen in generations:
            await service.persist(gen.generation_id, validation_for([name]))

        concept = await ConceptRepository(session).get_by_name(name)
        assert concept is not None

        rows = await GenerationConceptRepository(session).get_generations_for_concept(
            concept.concept_id
        )
        assert {r.generation_id for r in rows} == {g.generation_id for g in generations}

        total = await session.scalar(
            select(func.count())
            .select_from(Concept)
            .where(func.lower(func.btrim(Concept.canonical_name)) == name.lower())
        )
        assert total == 1

    async def test_concepts_are_shared_across_sessions(self, session, cname):
        """Canonical vocabulary is global, not per-session."""
        service = ConceptPersistenceService(session)
        name = cname("Self-Attention")
        a = await make_generation(session, session_id=uuid.uuid4())
        b = await make_generation(session, session_id=uuid.uuid4())

        r1 = await service.persist(a.generation_id, validation_for([name]))
        r2 = await service.persist(b.generation_id, validation_for([name.replace("-", " ")]))

        assert r1.concepts_created == 1
        assert r2.concepts_created == 0 and r2.concepts_reused == 1


# --- persistence details -------------------------------------------------


class TestPersistenceDetails:
    async def test_extraction_metadata_is_recorded(self, session):
        gen = await make_generation(session)
        await ConceptPersistenceService(session).persist(
            gen.generation_id, validation_for(["Transformer"])
        )
        link = (
            await GenerationConceptRepository(session).get_concepts_for_generation(
                gen.generation_id
            )
        )[0]
        assert link.extraction_method == EXTRACTION_METHOD
        assert link.extraction_version == EXTRACTION_VERSION

    async def test_positions_are_carried_from_the_nlp_stage(self, session):
        text_body = "Transformers use self-attention to model tokens."
        gen = await make_generation(session, full_response=text_body)
        extraction = extract_candidates(text_body)

        await ConceptPersistenceService(session).persist(
            gen.generation_id,
            validation_for(["Transformer", "Self-Attention"]),
            extraction=extraction,
        )

        links = await GenerationConceptRepository(session).get_concepts_for_generation(
            gen.generation_id
        )
        by_name = {link.concept.canonical_name: link for link in links}
        transformer = by_name["Transformer"]
        assert transformer.start_position == 0
        assert transformer.end_position == 12
        assert (
            text_body[transformer.start_position : transformer.end_position]
            == "Transformers"
        )

    async def test_confidence_becomes_relevance_score(self, session):
        gen = await make_generation(session)
        await ConceptPersistenceService(session).persist(
            gen.generation_id, validation_for(["Transformer"], confidence=0.83)
        )
        link = (
            await GenerationConceptRepository(session).get_concepts_for_generation(
                gen.generation_id
            )
        )[0]
        assert link.relevance_score == pytest.approx(0.83)

    async def test_low_confidence_is_skipped(self, session):
        gen = await make_generation(session)
        result = await ConceptPersistenceService(session).persist(
            gen.generation_id,
            validation_for(["Transformer"], confidence=0.30),
            min_confidence=0.7,
        )
        assert result.links_written == 0
        assert result.skipped_low_confidence == 1

    async def test_non_explorable_is_skipped(self, session):
        gen = await make_generation(session)
        validation = ConceptValidationResult(
            concepts=[
                ConceptCandidate(
                    term="thing", canonical_name="Thing",
                    concept_type=ConceptType.GENERIC_TERM,
                    explorable=False, confidence=0.9, reason="generic",
                )
            ]
        )
        result = await ConceptPersistenceService(session).persist(
            gen.generation_id, validation
        )
        assert result.links_written == 0
        assert result.skipped_not_explorable == 1

    async def test_deleting_a_generation_cascades_to_links(self, session):
        gen = await make_generation(session)
        await ConceptPersistenceService(session).persist(
            gen.generation_id, validation_for(["Transformer"])
        )
        await session.delete(gen)
        await session.flush()

        assert (
            await GenerationConceptRepository(session).count_for_generation(
                gen.generation_id
            )
            == 0
        )
        # The concept itself survives — it is shared vocabulary.
        assert await ConceptRepository(session).get_by_name("Transformer") is not None
