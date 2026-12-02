"""Migrations match the models, and run down and up cleanly."""

import psycopg
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine

import enc0re.models  # noqa: F401
from enc0re.db import Base, get_engine
from enc0re.migrate import downgrade, upgrade
from enc0re.variants import DEFAULT_PROFILE, ProfileDef
from tests.conftest import ADMIN_URL, db_url, recreate_database


def test_models_match_migrations():
    with get_engine().connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        diff = compare_metadata(ctx, Base.metadata)
    assert diff == [], f"models and migrations disagree; write a migration: {diff}"


def test_downgrade_and_upgrade_roundtrip():
    name = "enc0re_test_migrations"
    recreate_database(name)
    url = db_url(name)
    try:
        upgrade(url)
        downgrade(url, "base")
        upgrade(url)
        engine = create_engine(url)
        with engine.connect() as conn:
            assert conn.exec_driver_sql("SELECT count(*) FROM catalog_sync_state").scalar() == 1
            # Migration 0003 seeds exactly the application's default profile.
            seeded = conn.exec_driver_sql(
                "SELECT definition FROM variant_profile WHERE version = 1"
            ).scalar()
            assert ProfileDef.model_validate(seeded) == DEFAULT_PROFILE
        engine.dispose()
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
