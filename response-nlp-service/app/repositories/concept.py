"""Concept queries and race-safe creation."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, literal_column, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.models.concept import Concept
from app.repositories.base import BaseRepository
from app.services.canonicalization_service import canonicalization_service

logger = get_logger(__name__)

# The expression the unique index is built on. Referenced here so ON CONFLICT
# infers that exact index; PostgreSQL matches inference by expression, so this
# must stay identical to the migration's index definition.
_DEDUP_EXPR = func.lower(func.btrim(Concept.canonical_name))


class ConceptRepository(BaseRepository[Concept]):
    model = Concept

    def __init__(self, session: AsyncSession) -> None:
        super().__init__(session)

    async def get_by_name(self, name: str) -> Concept | None:
        """Case- and whitespace-insensitive lookup, using the unique index."""
        key = canonicalization_service.dedup_key(name)
        return await self.session.scalar(select(Concept).where(_DEDUP_EXPR == key))

    async def get_or_create_concept(
        self,
        canonical_name: str,
        concept_type: str,
        *,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[Concept, bool]:
        """Return the concept for this name, creating it only if absent.

        Returns ``(concept, created)``.

        Implemented as a single INSERT ... ON CONFLICT DO UPDATE rather than
        SELECT-then-INSERT. Between a SELECT and an INSERT another worker can
        insert the same name, and the loser gets a UniqueViolation that has
        already poisoned the surrounding transaction. The upsert pushes that
        race into the database, where the unique index resolves it atomically.

        DO UPDATE rather than DO NOTHING because DO NOTHING returns no row on
        conflict, forcing a second round-trip to fetch the winner. The update
        is a self-assignment of canonical_name — it changes nothing, and exists
        only so RETURNING always yields the row.

        The one real update is description: an existing NULL is filled from the
        incoming value, but a description already present is never overwritten.
        Enriching is safe; clobbering is not.
        """
        canonical = canonicalization_service.canonicalize(canonical_name, concept_type)
        if not canonical.is_valid:
            raise ValueError(f"Cannot canonicalize concept name: {canonical_name!r}")

        table = Concept.__table__
        stmt = (
            pg_insert(table)
            .values(
                canonical_name=canonical.canonical_name,
                concept_type=canonical.concept_type,
                description=description,
                metadata=metadata or {},
            )
            .on_conflict_do_update(
                index_elements=[_DEDUP_EXPR],
                set_={
                    "canonical_name": table.c.canonical_name,
                    "description": func.coalesce(
                        table.c.description, pg_insert(table).excluded.description
                    ),
                },
            )
            # xmax = 0 distinguishes an inserted tuple from one the DO UPDATE
            # touched. Verified against PostgreSQL rather than assumed; it is
            # the only way to know whether this call created the row, since
            # RETURNING itself looks identical either way.
            .returning(table, (literal_column("xmax") == 0).label("_inserted"))
        )

        row = (await self.session.execute(stmt)).mappings().one()
        created = bool(row["_inserted"])

        concept = await self.session.get(Concept, row["concept_id"])
        assert concept is not None

        logger.debug(
            "concept created" if created else "concept reused",
            # "name" is a reserved LogRecord attribute — see core.logging.safe_extra.
            extra={
                "concept_id": str(concept.concept_id),
                "concept_name": concept.canonical_name,
            },
        )
        return concept, created

    async def get_or_create_many(
        self, concepts: list[tuple[str, str]]
    ) -> dict[str, Concept]:
        """Resolve several names, keyed by dedup key.

        Sequential rather than a single multi-row upsert: a multi-row INSERT
        that conflicts on two rows with the same key inside one statement
        raises "ON CONFLICT DO UPDATE command cannot affect row a second time",
        which is exactly what a response mentioning "Transformer" and
        "transformers" would produce.
        """
        out: dict[str, Concept] = {}
        for name, concept_type in concepts:
            key = canonicalization_service.canonicalize(name, concept_type).dedup_key
            if key in out:
                continue
            concept, _ = await self.get_or_create_concept(name, concept_type)
            out[key] = concept
        return out

    async def list_by_type(
        self, concept_type: str, *, limit: int = 100
    ) -> Sequence[Concept]:
        stmt = (
            select(Concept)
            .where(Concept.concept_type == concept_type)
            .order_by(Concept.canonical_name)
            .limit(limit)
        )
        return (await self.session.scalars(stmt)).all()

    async def get_many(self, concept_ids: list[uuid.UUID]) -> Sequence[Concept]:
        if not concept_ids:
            return []
        stmt = select(Concept).where(Concept.concept_id.in_(concept_ids))
        return (await self.session.scalars(stmt)).all()
