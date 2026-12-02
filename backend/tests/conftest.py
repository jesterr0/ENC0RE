"""Test fixtures. Tests run against real PostgreSQL, never SQLite.

Set CLAIMS_TEST_ADMIN_URL to a superuser libpq URL if the default does not fit:
    postgresql://postgres:postgres@localhost:5432/postgres
Two throwaway databases are created per run: claims_test and claims_test_catalog.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import make_url, text
from sqlalchemy.orm import Session

ADMIN_URL = os.environ.get(
    "CLAIMS_TEST_ADMIN_URL", "postgresql://postgres:postgres@localhost:5432/postgres"
)
APP_DB = "claims_test"
CATALOG_DB = "claims_test_catalog"
FIXTURES = Path(__file__).parent / "fixtures"
PASSWORD = "correct horse battery"


def db_url(name: str, driver: str = "postgresql+psycopg") -> str:
    return (
        make_url(ADMIN_URL)
        .set(drivername=driver, database=name)
        .render_as_string(hide_password=False)
    )


def recreate_database(name: str) -> None:
    with psycopg.connect(ADMIN_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {name}")


@pytest.fixture(scope="session", autouse=True)
def _databases() -> Iterator[None]:
    recreate_database(APP_DB)
    recreate_database(CATALOG_DB)
    os.environ["CLAIMS_DATABASE_URL"] = db_url(APP_DB)
    os.environ["CLAIMS_CATALOG_DATABASE_URL"] = db_url(CATALOG_DB)
    os.environ["CLAIMS_SECURE_COOKIES"] = "false"  # TestClient talks plain http
    os.environ["CLAIMS_FRONTEND_DIR"] = ""
    _clear_caches()

    from claims.migrate import upgrade

    upgrade()
    with psycopg.connect(db_url(CATALOG_DB, "postgresql")) as conn:
        conn.execute((FIXTURES / "tmdb_service_schema.sql").read_text())
    yield
    from claims.db import get_engine

    get_engine().dispose()


def _clear_caches() -> None:
    from claims.config import get_config
    from claims.db import get_engine, get_sessionmaker

    get_config.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


APP_TABLES = (
    "outbox_delivery, outbox_event, consumer, sighting, release_source, hidden_suggestion, claim_event, access_link, user_session, instance_setting, claim, release, app_user, theme, "
    "catalog_title, catalog_genre, catalog_title_genre, catalog_season"
)
SOURCE_TABLES = (
    "movie_genres_assoc, series_genres_assoc, series_seasons, movie, series, "
    "movie_genres, series_genres"
)


@pytest.fixture(autouse=True)
def _clean(_databases) -> None:
    """Every test starts from empty tables."""
    from claims.db import get_engine
    from claims.variants import DEFAULT_PROFILE

    with get_engine().begin() as conn:
        conn.execute(text(f"TRUNCATE {APP_TABLES} RESTART IDENTITY CASCADE"))
        # TRUNCATE app_user CASCADE also empties variant_profile (it references
        # app_user), so re-seed version 1 exactly as migration 0003 does.
        conn.execute(text("TRUNCATE variant_profile"))
        conn.execute(
            text("INSERT INTO variant_profile (version, definition) VALUES (1, CAST(:d AS jsonb))"),
            {"d": DEFAULT_PROFILE.model_dump_json()},
        )
        conn.execute(
            text(
                "UPDATE catalog_sync_state SET requested_at = NULL, last_started_at = NULL,"
                " last_success_at = NULL, last_error_at = NULL, last_error = NULL,"
                " title_count = NULL, season_count = NULL, duration_seconds = NULL"
            )
        )
    with psycopg.connect(db_url(CATALOG_DB, "postgresql")) as conn:
        conn.execute(f"TRUNCATE {SOURCE_TABLES} CASCADE")


@pytest.fixture
def db() -> Iterator[Session]:
    from claims.db import get_sessionmaker

    session = get_sessionmaker()()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def source() -> Iterator[psycopg.Connection]:
    """Connection to the fake TMDB-Service database."""
    with psycopg.connect(db_url(CATALOG_DB, "postgresql")) as conn:
        yield conn


@pytest.fixture
def client() -> Iterator[TestClient]:
    from claims.web.app import create_app

    with TestClient(create_app()) as c:
        yield c


def make_user(db: Session, username: str, role: str = "member", password: str = PASSWORD):
    from claims.auth.passwords import hash_password
    from claims.models import User

    user = User(username=username, password_hash=hash_password(password), role=role)
    db.add(user)
    db.commit()
    return user


def login(client: TestClient, username: str, password: str = PASSWORD) -> dict:
    """Log in and make the client send the session's CSRF token from now on."""
    r = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"X-CSRF-Token": "anonymous"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    client.headers["X-CSRF-Token"] = body["csrf_token"]
    return body
