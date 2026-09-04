"""The generation_concepts join table — which concepts appear in which response."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, metadata_column

if TYPE_CHECKING:
    from app.db.models.concept import Concept
    from app.db.models.generation import Generation


class GenerationConcept(Base):
    __tablename__ = "generation_concepts"

    # Composite natural primary key. One row per concept per generation, so a
    # re-run of the extractor UPSERTs instead of duplicating — the property
    # that makes Batch 2's pipeline safely re-runnable.
    generation_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("generations.generation_id", ondelete="CASCADE"),
        primary_key=True,
    )
    concept_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("concepts.concept_id", ondelete="CASCADE"),
        primary_key=True,
    )

    relevance_score: Mapped[float | None] = mapped_column(Float, nullable=True)

    extraction_method: Mapped[str] = mapped_column(String(64), nullable=False)
    extraction_version: Mapped[str] = mapped_column(String(32), nullable=False)

    # Character offsets into generations.full_response, for highlighting the
    # clickable span in the UI.
    start_position: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_position: Mapped[int | None] = mapped_column(Integer, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    meta: Mapped[dict[str, Any]] = metadata_column()

    generation: Mapped[Generation] = relationship(
        "Generation", back_populates="concepts", lazy="raise"
    )
    concept: Mapped[Concept] = relationship(
        "Concept", back_populates="generations", lazy="raise"
    )

    __table_args__ = (
        CheckConstraint(
            "relevance_score IS NULL OR (relevance_score >= 0 AND relevance_score <= 1)",
            name="relevance_score_range",
        ),
        # Either both offsets or neither, and the span must be non-empty and
        # correctly ordered. A half-set span is a bug that would surface as a
        # broken highlight far from its cause.
        CheckConstraint(
            "(start_position IS NULL) = (end_position IS NULL)",
            name="span_both_or_neither",
        ),
        CheckConstraint(
            "start_position IS NULL OR (start_position >= 0 AND end_position > start_position)",
            name="span_well_formed",
        ),
        # The reverse direction: "every generation mentioning this concept,
        # best first". Needed because concept_id is not the leading PK column.
        Index(
            "ix_generation_concepts_concept_id_relevance",
            "concept_id",
            text("relevance_score DESC NULLS LAST"),
        ),
    )
