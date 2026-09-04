"""Declarative base and shared column types."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, MetaData, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Deterministic constraint names.
#
# Without this, PostgreSQL names constraints and Alembic emits migrations that
# reference names it cannot predict — so `alembic downgrade` fails to drop what
# `upgrade` created. Setting the convention up front is what makes autogenerate
# reversible, and it must be set BEFORE any table is defined.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    def __repr__(self) -> str:
        pk = self.__mapper__.primary_key
        parts = ", ".join(f"{c.name}={getattr(self, c.name)!r}" for c in pk)
        return f"<{type(self).__name__} {parts}>"


class TimestampMixin:
    """created_at / updated_at, maintained by the database.

    ``server_default``/``onupdate`` at the DB level rather than Python defaults:
    a row written by a migration, a backfill script or psql gets the same
    treatment as one written by the ORM.
    """

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=text("now()"),
        onupdate=text("now()"),
        nullable=False,
    )


def metadata_column(**kwargs: Any) -> Mapped[dict[str, Any]]:
    """A JSONB ``metadata`` column.

    The Python attribute cannot be called ``metadata`` — Declarative reserves
    that name for the MetaData object — so every model maps the attribute
    ``meta`` to the column ``metadata``. This helper keeps that indirection in
    one place so it cannot be spelled inconsistently.
    """
    return mapped_column(
        "metadata",
        JSONB,
        nullable=False,
        server_default=text("'{}'::jsonb"),
        default=dict,
        **kwargs,
    )
