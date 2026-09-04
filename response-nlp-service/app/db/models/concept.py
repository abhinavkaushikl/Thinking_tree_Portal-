"""The concepts table — canonical, cross-session vocabulary."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import CheckConstraint, Index, String, Text, text
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, metadata_column

if TYPE_CHECKING:
    from app.db.models.generation_concept import GenerationConcept


class Concept(Base, TimestampMixin):
    __tablename__ = "concepts"

    concept_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )

    canonical_name: Mapped[str] = mapped_column(String(255), nullable=False)
    concept_type: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    meta: Mapped[dict[str, Any]] = metadata_column()

    generations: Mapped[list[GenerationConcept]] = relationship(
        "GenerationConcept",
        back_populates="concept",
        cascade="all, delete-orphan",
        lazy="raise",
    )

    __table_args__ = (
        CheckConstraint(
            "length(btrim(canonical_name)) > 0", name="canonical_name_not_blank"
        ),
        CheckConstraint(
            "concept_type ~ '^[a-z][a-z0-9_]{0,63}$'", name="concept_type_format"
        ),
        # Case-insensitive uniqueness on the expression rather than a stored
        # column: this is the dedup guarantee, and it cannot drift from
        # canonical_name because there is no second value to keep in sync.
        # Batch 2's extractor will UPSERT against it.
        Index(
            "uq_concepts_canonical_name_lower",
            text("lower(btrim(canonical_name))"),
            unique=True,
        ),
        Index("ix_concepts_concept_type", "concept_type"),
    )
