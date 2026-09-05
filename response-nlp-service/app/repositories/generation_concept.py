"""generation_concepts: linking concepts to the response they appeared in."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.core.logging import get_logger
from app.db.models.concept import Concept
from app.db.models.generation_concept import GenerationConcept
from app.repositories.base import BaseRepository

logger = get_logger(__name__)

# Identifies which pipeline produced these links. Bump the version whenever the
# extraction chain changes in a way that would produce different spans or
# scores, so old rows stay attributable to the pipeline that wrote them.
EXTRACTION_METHOD = "spacy+noun_phrase+ner+terminology+llm_validation"
EXTRACTION_VERSION = "v1"


class GenerationConceptRepository(BaseRepository[GenerationConcept]):
    model = GenerationConcept

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def create_generation_concept(
        self,
        generation_id: uuid.UUID,
        concept_id: uuid.UUID,
        *,
        relevance_score: float | None = None,
        start_position: int | None = None,
        end_position: int | None = None,
        extraction_method: str = EXTRACTION_METHOD,
        extraction_version: str = EXTRACTION_VERSION,
        metadata: dict[str, Any] | None = None,
    ) -> GenerationConcept:
        """Insert or refresh the link between a generation and a concept.

        Idempotent by construction: the composite primary key
        (generation_id, concept_id) makes a duplicate impossible, and
        ON CONFLICT DO UPDATE turns a re-run into a refresh instead of an
        IntegrityError. Re-processing a generation therefore updates scores and
        spans in place rather than accumulating rows.
        """
        table = GenerationConcept.__table__
        excluded = pg_insert(table).excluded

        stmt = (
            pg_insert(table)
            .values(
                generation_id=generation_id,
                concept_id=concept_id,
                relevance_score=relevance_score,
                start_position=start_position,
                end_position=end_position,
                extraction_method=extraction_method,
                extraction_version=extraction_version,
                metadata=metadata or {},
            )
            .on_conflict_do_update(
                index_elements=["generation_id", "concept_id"],
                set_={
                    "relevance_score": excluded.relevance_score,
                    "start_position": excluded.start_position,
                    "end_position": excluded.end_position,
                    "extraction_method": excluded.extraction_method,
                    "extraction_version": excluded.extraction_version,
                    "metadata": excluded.metadata,
                },
            )
            .returning(table.c.generation_id, table.c.concept_id)
        )

        await self.session.execute(stmt)
        link = await self.session.get(GenerationConcept, (generation_id, concept_id))
        assert link is not None
        return link

    async def create_many(
        self, generation_id: uuid.UUID, links: list[dict[str, Any]]
    ) -> int:
        """Write several links for one generation. Returns rows affected."""
        if not links:
            return 0

        # Deduplicate on concept_id first: a single multi-row upsert that hits
        # the same key twice raises "ON CONFLICT DO UPDATE command cannot
        # affect row a second time", which happens whenever two candidate
        # spellings resolved to one concept.
        by_concept: dict[uuid.UUID, dict[str, Any]] = {}
        for link in links:
            by_concept[link["concept_id"]] = link

        for link in by_concept.values():
            await self.create_generation_concept(generation_id, **link)
        return len(by_concept)

    async def get_concepts_for_generation(
        self, generation_id: uuid.UUID
    ) -> Sequence[GenerationConcept]:
        """Links for one generation, best relevance first, with concepts loaded.

        joinedload because the caller almost always wants the concept name;
        without it, the models' ``lazy="raise"`` would turn the access into a
        MissingGreenlet rather than a silent N+1 — deliberate, but only useful
        if the eager path exists.
        """
        stmt = (
            select(GenerationConcept)
            .options(joinedload(GenerationConcept.concept))
            .where(GenerationConcept.generation_id == generation_id)
            .order_by(
                GenerationConcept.relevance_score.desc().nullslast(),
            )
        )
        return (await self.session.scalars(stmt)).unique().all()

    async def get_generations_for_concept(
        self, concept_id: uuid.UUID, *, limit: int = 100
    ) -> Sequence[GenerationConcept]:
        """The reverse direction — every response that mentioned this concept."""
        stmt = (
            select(GenerationConcept)
            .where(GenerationConcept.concept_id == concept_id)
            .order_by(GenerationConcept.relevance_score.desc().nullslast())
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all()

    async def count_for_generation(self, generation_id: uuid.UUID) -> int:
        from sqlalchemy import func

        return int(
            await self.session.scalar(
                select(func.count())
                .select_from(GenerationConcept)
                .where(GenerationConcept.generation_id == generation_id)
            )
            or 0
        )

    async def delete_for_generation(self, generation_id: uuid.UUID) -> int:
        from sqlalchemy import delete

        result = await self.session.execute(
            delete(GenerationConcept).where(
                GenerationConcept.generation_id == generation_id
            )
        )
        return result.rowcount or 0
