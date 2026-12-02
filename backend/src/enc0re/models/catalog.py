"""Local projection of the TMDB-Service catalog.

See docs/decisions/0001-catalog-boundary.md. These tables are rebuilt and
swapped by enc0re.catalog.sync on every refresh, so:

* nothing else may hold a foreign key to them, and
* every index here must also be listed in enc0re.catalog.sync.PROJECTION_TABLES
  (tests/test_catalog_sync.py checks the two agree).
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base

MEDIA_TYPES = ("movie", "tv")


class CatalogTitle(Base):
    __tablename__ = "catalog_title"

    media_type: Mapped[str] = mapped_column(String(8), primary_key=True)
    tmdb_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    title: Mapped[str | None] = mapped_column(Text)
    original_title: Mapped[str | None] = mapped_column(Text)
    release_date: Mapped[date | None] = mapped_column(Date)
    original_language: Mapped[str | None] = mapped_column(String(64))
    popularity: Mapped[float | None]
    vote_count: Mapped[int | None] = mapped_column(BigInteger)
    imdb_id: Mapped[str | None] = mapped_column(String(16))
    poster_path: Mapped[str | None] = mapped_column(String(255))

    __table_args__ = (
        # Lets Browse walk titles in display order and stop after one page.
        Index(
            "ix_catalog_title_browse",
            "media_type",
            text("popularity DESC NULLS LAST"),
            "tmdb_id",
        ),
        # Matching resolves sightings that only carry an IMDb ID.
        Index("ix_catalog_title_imdb_id", "imdb_id"),
    )


class CatalogGenre(Base):
    __tablename__ = "catalog_genre"

    media_type: Mapped[str] = mapped_column(String(8), primary_key=True)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str | None] = mapped_column(String(255))


class CatalogTitleGenre(Base):
    __tablename__ = "catalog_title_genre"

    media_type: Mapped[str] = mapped_column(String(8), primary_key=True)
    genre_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tmdb_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)


class CatalogSeason(Base):
    __tablename__ = "catalog_season"

    series_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    season_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)
    air_date: Mapped[date | None] = mapped_column(Date)
    episode_count: Mapped[int | None] = mapped_column(Integer)


class CatalogSyncState(Base):
    """Single row (id = 1) describing the projection's freshness. Not swapped."""

    __tablename__ = "catalog_sync_state"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    title_count: Mapped[int | None] = mapped_column(BigInteger)
    season_count: Mapped[int | None] = mapped_column(BigInteger)
    duration_seconds: Mapped[float | None]

    __table_args__ = (CheckConstraint("id = 1", name="singleton"),)
