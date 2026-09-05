"""
generation_terms — terminology prepared by the first LLM call.

WHY THIS IS NOT `concepts`
──────────────────────────
`concepts` is canonical, cross-session vocabulary: "Transformer" is one row
however many responses mention it. That is right for a concept graph and wrong
for this feature, because a definition here is only true *inside one response*.
"Java" in a lesson about islands and "Java" in a lesson about programming are
the same string and different terms, so a shared row would have to pick one
meaning and be wrong for the other.

Every row is therefore scoped to the generation it came from. The two tables
coexist deliberately: `concepts` answers "what ideas exist across the corpus",
`generation_terms` answers "what did THIS passage mean by this word".
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.db.models.generation import Generation


class GenerationTerm(Base, TimestampMixin):
    __tablename__ = "generation_terms"

    term_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    generation_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("generations.generation_id", ondelete="CASCADE"),
        nullable=False,
    )

    term: Mapped[str] = mapped_column(String(80), nullable=False)
    definition: Mapped[str | None] = mapped_column(Text, nullable=True)
    relevance: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The sentence the term appeared in — what makes the second agent's answer
    # about this passage rather than about the word in general.
    context: Mapped[str | None] = mapped_column(Text, nullable=True)
    difficulty: Mapped[str] = mapped_column(
        String(8), nullable=False, server_default=text("'medium'")
    )
    position: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Self-referencing FK — the recursion.
    #
    # NULL means the term came from the generation's own text (the page).
    # Set means it was found inside ANOTHER term's explanation, one level
    # deeper. Same shape as generations.parent_generation_id, for the same
    # reason: a tree is a relational structure and this one is already proven
    # here.
    parent_term_id: Mapped[uuid.UUID | None] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("generation_terms.term_id", ondelete="CASCADE"),
        nullable=True,
    )
    # Derived by trigger from the parent, never trusted from the client — the
    # same argument as generations.depth.
    depth: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )

    # Filled by the SECOND agent, on demand. NULL means nobody has asked yet —
    # which is the whole design: prepared early, generated only when wanted.
    explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    explained_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    generation: Mapped[Generation] = relationship(
        "Generation", back_populates="terms", lazy="raise"
    )
    parent: Mapped[GenerationTerm | None] = relationship(
        "GenerationTerm",
        remote_side=[term_id],
        back_populates="children",
    )
    children: Mapped[list[GenerationTerm]] = relationship(
        "GenerationTerm",
        back_populates="parent",
        cascade="all, delete-orphan",
        # Never load a subtree implicitly; panel navigation walks it one level
        # at a time, and under async a lazy load raises MissingGreenlet anyway.
        lazy="raise",
    )

    __table_args__ = (
        # One row per term per parent, per generation.
        #
        # parent_term_id is part of the key because the same word legitimately
        # means different things at different points in a tree — "vector" under
        # "self-attention" is not "vector" under "GPU". NULLS NOT DISTINCT so
        # page-level terms (parent NULL) still collide correctly with each
        # other, which is what keeps re-persisting a generation idempotent.
        UniqueConstraint(
            "generation_id",
            "parent_term_id",
            "term",
            name="generation_term_uq",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("length(btrim(term)) > 0", name="term_not_blank"),
        CheckConstraint(
            "difficulty IN ('low', 'medium', 'high')", name="difficulty_valid"
        ),
        CheckConstraint("position IS NULL OR position >= 0", name="position_valid"),
        CheckConstraint("depth >= 0", name="depth_non_negative"),
        CheckConstraint(
            "parent_term_id IS DISTINCT FROM term_id", name="no_self_parent"
        ),
        # Root <=> depth 0, both directions, so neither can be faked.
        CheckConstraint(
            "(parent_term_id IS NULL) = (depth = 0)", name="root_iff_depth_zero"
        ),
        CheckConstraint(
            "(explanation IS NULL) = (explained_at IS NULL)",
            name="explanation_timestamped",
        ),
        Index("ix_generation_terms_generation_id", "generation_id"),
        # "children of this term" — and the index the self-FK cascade needs.
        Index("ix_generation_terms_parent_term_id", "parent_term_id"),
        # The dedup lookup: "has this word already appeared shallower in this
        # session?" Ordered by depth so the shallowest home is found first.
        Index("ix_generation_terms_term_depth", "term", "depth"),
    )
