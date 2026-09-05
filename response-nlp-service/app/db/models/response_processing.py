"""The response_processing table — pipeline state per generation.

Kept separate from ``generations`` on purpose. A generation is an immutable
historical fact; its processing status is mutable operational state that will be
written repeatedly by workers. Splitting them means the hot write path of the
pipeline never contends with reads of the response itself, and generations can
stay append-only.
"""

from __future__ import annotations

import enum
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
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

if TYPE_CHECKING:
    from app.db.models.generation import Generation


class ConceptStatus(str, enum.Enum):
    """Lifecycle of concept extraction for one generation.

        pending -> processing -> completed
                             \\-> failed -> (retry) processing
    """

    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(member.value for member in cls)


# VARCHAR + CHECK rather than a PostgreSQL ENUM type. Adding a status later is
# then a one-line constraint swap inside a normal migration, instead of an
# ALTER TYPE ... ADD VALUE, which cannot run inside a transaction block on
# older servers and is awkward to reverse.
_STATUS_IN = ", ".join(f"'{v}'" for v in ConceptStatus.values())


class ResponseProcessing(Base):
    __tablename__ = "response_processing"

    generation_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("generations.generation_id", ondelete="CASCADE"),
        primary_key=True,
    )

    concept_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        server_default=text(f"'{ConceptStatus.PENDING.value}'"),
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        onupdate=text("now()"),
        nullable=False,
    )

    # Lease held by whoever is processing this row.
    #
    # Without it, a worker killed mid-run leaves concept_status='processing'
    # forever: the claim guard only lets pending/failed rows be taken, so no
    # other worker will ever touch it and the generation is silently lost.
    # An expiring lease makes the stuck state self-healing — recovery reclaims
    # anything whose lease has run out, and a live worker renews as it goes.
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    generation: Mapped[Generation] = relationship(
        "Generation", back_populates="processing", lazy="raise"
    )

    __table_args__ = (
        CheckConstraint(f"concept_status IN ({_STATUS_IN})", name="concept_status_valid"),
        CheckConstraint("attempt_count >= 0", name="attempt_count_non_negative"),
        CheckConstraint(
            "completed_at IS NULL OR started_at IS NOT NULL",
            name="completed_requires_started",
        ),
        # The claim query for Batch 2's worker: "give me the next N rows to
        # process". Partial, so the index holds only the work queue and not the
        # completed rows that will come to dominate the table.
        Index(
            "ix_response_processing_pending",
            "updated_at",
            postgresql_where=text("concept_status IN ('pending', 'failed')"),
        ),
        Index("ix_response_processing_concept_status", "concept_status"),
        # The recovery sweep: find expired leases without scanning the table.
        Index(
            "ix_response_processing_expired_lease",
            "lease_expires_at",
            postgresql_where=text("concept_status = 'processing'"),
        ),
    )
