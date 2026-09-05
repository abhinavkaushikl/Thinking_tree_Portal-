"""The generations table — one row per stored LLM response."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, metadata_column

if TYPE_CHECKING:
    from app.db.models.generation_concept import GenerationConcept
    from app.db.models.generation_term import GenerationTerm
    from app.db.models.response_processing import ResponseProcessing


class Generation(Base):
    __tablename__ = "generations"

    # A BEFORE INSERT trigger derives `depth` from the parent, so the value the
    # ORM sent is not the value the row ends up with. Without eager_defaults,
    # SQLAlchemy keeps its own stale copy and `generation.depth` silently
    # disagrees with the database until something refreshes it.
    # eager_defaults makes the INSERT use RETURNING, so server-assigned values
    # come straight back.
    __mapper_args__ = {"eager_defaults": True}

    generation_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    session_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)

    # Self-referencing FK: this single column is the exploration tree.
    # ondelete CASCADE so purging a root removes its subtree in one statement
    # rather than requiring the application to walk it.
    parent_generation_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("generations.generation_id", ondelete="CASCADE"),
        nullable=True,
    )

    # The concept whose exploration produced this generation. No FK to concepts
    # in this batch: concept rows are written by the extraction pipeline that
    # Batch 2 introduces, and a hard FK here would make a generation
    # unwritable until that pipeline exists.
    concept_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True), nullable=True
    )

    user_query: Mapped[str | None] = mapped_column(Text, nullable=True)
    full_response: Mapped[str] = mapped_column(Text, nullable=False)

    depth: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))

    model: Mapped[str | None] = mapped_column(String(255), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )
    meta: Mapped[dict[str, Any]] = metadata_column()

    # --- relationships ---------------------------------------------------
    parent: Mapped[Generation | None] = relationship(
        "Generation",
        remote_side=[generation_id],
        back_populates="children",
    )
    children: Mapped[list[Generation]] = relationship(
        "Generation",
        back_populates="parent",
        cascade="all, delete-orphan",
        # Never load the subtree implicitly. Tree reads go through an explicit
        # recursive CTE in the repository; lazy-loading children would issue a
        # query per node and, under async, raise MissingGreenlet instead.
        lazy="raise",
    )
    concepts: Mapped[list[GenerationConcept]] = relationship(
        "GenerationConcept",
        back_populates="generation",
        cascade="all, delete-orphan",
        lazy="raise",
    )
    terms: Mapped[list[GenerationTerm]] = relationship(
        "GenerationTerm",
        back_populates="generation",
        cascade="all, delete-orphan",
        lazy="raise",
    )
    processing: Mapped[ResponseProcessing | None] = relationship(
        "ResponseProcessing",
        back_populates="generation",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="raise",
    )

    __table_args__ = (
        CheckConstraint("depth >= 0", name="depth_non_negative"),
        # Root <=> depth 0, in both directions, so neither can be faked.
        CheckConstraint(
            "(parent_generation_id IS NULL) = (depth = 0)",
            name="root_iff_depth_zero",
        ),
        CheckConstraint(
            "parent_generation_id IS DISTINCT FROM generation_id",
            name="no_self_parent",
        ),
        CheckConstraint("length(btrim(full_response)) > 0", name="response_not_blank"),
        Index("ix_generations_session_id_created_at", "session_id", "created_at"),
        # Also the index the self-FK cascade needs; without it every delete of a
        # parent sequentially scans the table looking for children.
        Index("ix_generations_parent_generation_id", "parent_generation_id"),
        Index(
            "ix_generations_concept_id",
            "concept_id",
            postgresql_where=text("concept_id IS NOT NULL"),
        ),
    )
