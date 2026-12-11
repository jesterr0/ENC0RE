"""Test fixtures. Tests run against real PostgreSQL, never SQLite.

Set ENC0RE_TEST_ADMIN_URL to a superuser libpq URL if the default does not fit:
    postgresql://postgres:postgres@localhost:5432/postgres
Two throwaway databases are created per run: enc0re_test and enc0re_test_catalog.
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
    "ENC0RE_TEST_ADMIN_URL", "postgresql://postgres:postgres@localhost:5432/postgres"
)
APP_DB = "enc0re_test"
CATALOG_DB = "enc0re_test_catalog"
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
    os.environ["ENC0RE_DATABASE_URL"] = db_url(APP_DB)
    os.environ["ENC0RE_CATALOG_DATABASE_URL"] = db_url(CATALOG_DB)
    os.environ["ENC0RE_SECURE_COOKIES"] = "false"  # TestClient talks plain http
    os.environ["ENC0RE_FRONTEND_DIR"] = ""
    _clear_caches()

    from enc0re.migrate import upgrade

    upgrade()
    with psycopg.connect(db_url(CATALOG_DB, "postgresql")) as conn:
        conn.execute((FIXTURES / "tmdb_service_schema.sql").read_text())
    yield
    from enc0re.db import get_engine

    get_engine().dispose()


def _clear_caches() -> None:
    from enc0re.config import get_config
    from enc0re.db import get_engine, get_sessionmaker

    get_config.cache_clear()
    get_engine.cache_clear()
    get_sessionmaker.cache_clear()


APP_TABLES = (
    "inbox_notice, suggestion_removal_request, "
    "checklist_member, checklist_item, checklist, "
    "forum_news_dismissal, forum_read_mark, forum_read, forum_post, forum_topic, forum_category, "
    "tool_ack, tool_release, tool, title_block, member_label_assignment, member_label, api_token, outbox_delivery, outbox_event, consumer_subscription, consumer, sighting, release_source, hidden_suggestion, claim_event, access_link, user_session, instance_setting, claim, release, app_user, theme, "
    "catalog_title, catalog_genre, catalog_title_genre, catalog_season, catalog_episode_group_part, "
    "catalog_movie_availability, catalog_season_availability, worker_status, extension_status, log_entry"
)
SOURCE_TABLES = (
    "movie_genres_assoc, series_genres_assoc, series_seasons, movie, series, "
    "movie_genres, series_genres, series_episode_group_parts, series_episode_groups, "
    "movie_release_dates, series_last_episode_to_air, series_next_episode_to_air"
)


@pytest.fixture(autouse=True)
def _clean(_databases) -> None:
    """Every test starts from empty tables."""
    from enc0re.db import get_engine
    from enc0re.variants import DEFAULT_PROFILE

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


@pytest.fixture(autouse=True)
def no_stored_logs() -> Iterator[None]:
    """Commands such as `enc0re web` store logs; a test of one must not leave that on."""
    yield
    from enc0re import logs

    logs.uninstall()


@pytest.fixture
def db() -> Iterator[Session]:
    from enc0re.db import get_sessionmaker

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
    from enc0re.web.app import create_app

    with TestClient(create_app()) as c:
        yield c


def make_user(db: Session, username: str, role: str = "member", password: str = PASSWORD):
    from enc0re.auth.passwords import hash_password
    from enc0re.models import User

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
