"""Transactional outbox.

A row here is written in the SAME transaction as the generation that caused it.
That is the entire point: if the generation commits, the event exists; if the
generation rolls back, so does the event. There is no window in which a
generation exists without its event, which is the failure that "publish after
commit" cannot avoid — the process can die between the two.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class OutboxStatus(str, enum.Enum):
    PENDING = "pending"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    FAILED = "failed"

    @classmethod
    def values(cls) -> tuple[str, ...]:
        return tuple(m.value for m in cls)


_STATUS_IN = ", ".join(f"'{v}'" for v in OutboxStatus.values())


class OutboxEvent(Base):
    __tablename__ = "outbox_events"

    event_id: Mapped[uuid.UUID] = mapped_column(
        PgUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)

    # The entity the event is about — generation_id for response.created.
    # No FK: an event must remain deliverable (and auditable) even after the
    # generation it describes has been purged.
    aggregate_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)

    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )

    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default=text("'pending'")
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Retry backoff. A failed event becomes claimable again once now() passes
    # this, so a poison message cannot spin the consumer at full speed.
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(f"status IN ({_STATUS_IN})", name="status_valid"),
        CheckConstraint("attempt_count >= 0", name="attempt_count_non_negative"),
        CheckConstraint("length(btrim(event_type)) > 0", name="event_type_not_blank"),
        # The claim query. Partial, so the index holds only undelivered work
        # and does not grow with the published events that will dominate.
        Index(
            "ix_outbox_events_claimable",
            "available_at",
            postgresql_where=text("status IN ('pending', 'failed')"),
        ),
        Index("ix_outbox_events_aggregate_id", "aggregate_id"),
        Index("ix_outbox_events_status", "status"),
    )
