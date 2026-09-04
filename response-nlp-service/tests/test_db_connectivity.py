"""Database connectivity and schema shape."""

from __future__ import annotations

import pytest
from sqlalchemy import inspect, text

from app.db.models import Base
from app.db.session import check_database_connection, engine

pytestmark = pytest.mark.integration

EXPECTED_TABLES = {
    "generations",
    "concepts",
    "generation_concepts",
    "response_processing",
}


async def test_connection_check(db_available):
    if not db_available:
        pytest.skip("PostgreSQL not reachable")
    assert await check_database_connection() is True


async def test_can_execute_query(session):
    assert await session.scalar(text("SELECT 1")) == 1


async def test_server_is_postgres(session):
    version = await session.scalar(text("SHOW server_version"))
    assert int(str(version).split(".")[0]) >= 13, "gen_random_uuid() needs PG13+"


async def test_migration_has_been_applied(session):
    """Fails loudly if someone runs the suite before `alembic upgrade head`."""
    applied = await session.scalar(text("SELECT count(*) FROM alembic_version"))
    assert applied == 1, "run: alembic upgrade head"


async def test_all_tables_exist(db_available):
    if not db_available:
        pytest.skip("PostgreSQL not reachable")
    async with engine.connect() as conn:
        names = await conn.run_sync(lambda c: set(inspect(c).get_table_names()))
    assert EXPECTED_TABLES <= names, f"missing: {EXPECTED_TABLES - names}"


async def test_models_match_database(db_available):
    """Every mapped column exists in the live table.

    Guards the drift that appears when a model is edited and the migration is
    forgotten — the failure would otherwise surface as a query error in prod.
    """
    if not db_available:
        pytest.skip("PostgreSQL not reachable")

    async with engine.connect() as conn:
        for table in Base.metadata.sorted_tables:
            actual = await conn.run_sync(
                lambda c, t=table.name: {col["name"] for col in inspect(c).get_columns(t)}
            )
            expected = {c.name for c in table.columns}
            assert expected == actual, (
                f"{table.name}: model has {expected - actual}, "
                f"db has {actual - expected}"
            )


async def test_self_referencing_fk_exists(db_available):
    """The tree depends on this FK; assert it survived the migration."""
    if not db_available:
        pytest.skip("PostgreSQL not reachable")
    async with engine.connect() as conn:
        fks = await conn.run_sync(
            lambda c: inspect(c).get_foreign_keys("generations")
        )
    assert any(
        fk["referred_table"] == "generations"
        and fk["constrained_columns"] == ["parent_generation_id"]
        for fk in fks
    ), "generations.parent_generation_id -> generations.generation_id is missing"
