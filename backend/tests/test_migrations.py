"""Migrations match the models, and run down and up cleanly."""

import psycopg
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import create_engine

import enc0re.models  # noqa: F401
from enc0re.db import Base, get_engine
from enc0re.migrate import MIGRATIONS_DIR, downgrade, upgrade
from enc0re.variants import DEFAULT_PROFILE, ProfileDef
from tests.conftest import ADMIN_URL, db_url, recreate_database

# The newest revision: migration files are numbered 0001, 0002, ...
HEAD = max(p.name[:4] for p in (MIGRATIONS_DIR / "versions").glob("0*.py"))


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
            # The initial migration seeds exactly the application's default profile.
            seeded = conn.exec_driver_sql(
                "SELECT definition FROM variant_profile WHERE version = 1"
            ).scalar()
            assert ProfileDef.model_validate(seeded) == DEFAULT_PROFILE
        engine.dispose()
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def test_one_initial_migration():
    """Squashed before 0.1.0: releases start from a single baseline and only append."""
    from enc0re.migrate import MIGRATIONS_DIR

    files = sorted(p.name for p in (MIGRATIONS_DIR / "versions").glob("0*.py"))
    assert files[0] == "0001_initial_schema.py"


def test_database_at_the_old_development_head_is_restamped():
    name = "enc0re_test_squashed"
    recreate_database(name)
    url = db_url(name)
    try:
        upgrade(url, "0001")  # the old development head had exactly this schema
        engine = create_engine(url)
        with engine.begin() as conn:
            conn.exec_driver_sql("UPDATE alembic_version SET version_num = '0012'")
        upgrade(url)  # would fail with "Can't locate revision 0012" without the restamp
        with engine.connect() as conn:
            head = conn.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
            assert head == HEAD  # restamped to 0001, then upgraded
        engine.dispose()
    finally:
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def test_no_revision_reuses_a_squashed_id():
    """A database at a squashed ID is restamped on start, so a real revision
    with that ID would be undone and its successors re-run."""
    from enc0re.migrate import SQUASHED

    ids = {p.name[:4] for p in (MIGRATIONS_DIR / "versions").glob("0*.py")}
    assert ids.isdisjoint(SQUASHED)


def test_admin_upgrade_preserves_accounts_and_revokes_only_pending_privileged_links():
    name = "enc0re_test_admin_migration"
    recreate_database(name)
    url = db_url(name)
    engine = create_engine(url)
    try:
        upgrade(url, "0021")
        with engine.begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO app_user (id, username, password_hash, role) VALUES "
                "(1, 'manager', 'hash', 'manager'), (2, 'member', 'hash', 'member')"
            )
            conn.exec_driver_sql(
                "INSERT INTO access_link (kind, token_hash, role, user_id, expires_at, used_at) "
                "VALUES ('invite','staff', 'manager', NULL, now() + interval '1 day', NULL), "
                "('invite', 'member', 'member', NULL, now() + interval '1 day', NULL), "
                "('password_reset', 'reset', NULL, 2, now() + interval '1 day', NULL), "
                "('invite', 'used', 'manager', NULL, now() + interval '1 day', now()), "
                "('invite', 'expired', 'manager', NULL, now() - interval '1 day', NULL)"
            )
        upgrade(url)
        with engine.begin() as conn:
            assert conn.exec_driver_sql(
                "SELECT role FROM app_user ORDER BY id"
            ).scalars().all() == [
                "manager",
                "member",
            ]
            revoked = conn.exec_driver_sql(
                "SELECT token_hash FROM access_link WHERE revoked_at IS NOT NULL"
            )
            assert set(revoked.scalars()) == {"staff", "reset"}
            conn.exec_driver_sql("UPDATE app_user SET role = 'admin' WHERE id = 1")
    finally:
        engine.dispose()
        with psycopg.connect(ADMIN_URL, autocommit=True) as admin:
            admin.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
