"""Local projection of the TMDB-Service catalog.

See docs/reference/decisions/0001-catalog-boundary.md. These tables are rebuilt and
swapped by enc0re.catalog.sync on every refresh, so:

* nothing else may hold a foreign key to them, and
* every index here must also be listed in enc0re.catalog.sync.PROJECTION_TABLES
  (tests/test_catalog_sync.py checks the two agree).
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Double,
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
    overview: Mapped[str | None] = mapped_column(Text)
    tagline: Mapped[str | None] = mapped_column(Text)
    vote_average: Mapped[float | None]
    # TMDB's release status ("Released", "Returning Series", ...).
    status: Mapped[str | None] = mapped_column(String(64))
    # Minutes; movies only.
    runtime: Mapped[int | None] = mapped_column(Integer)
    # Series only.
    episode_count: Mapped[int | None] = mapped_column(Integer)
    # ISO 3166-1 codes, comma-separated ("US,GB").
    origin_country: Mapped[str | None] = mapped_column(String(64))
    # Series only: TMDB's type ("Scripted", "Miniseries", "Reality", ...).
    series_type: Mapped[str | None] = mapped_column(String(64))
    # Series only.
    last_air_date: Mapped[date | None] = mapped_column(Date)
    # Folded title and original title, "title|original" (enc0re.catalog.search).
    # Generated, so the sync's COPY fills it without a second pass.
    search_key: Mapped[str | None] = mapped_column(
        Text,
        Computed(
            "coalesce(enc0re_fold(title), '') || '|' || coalesce(enc0re_fold(original_title), '')",
            persisted=True,
        ),
    )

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
        # Title search: substring and prefix matches on the folded key.
        Index(
            "ix_catalog_title_search_key",
            "search_key",
            postgresql_using="gin",
            postgresql_ops={"search_key": "gin_trgm_ops"},
        ),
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


class CatalogMovieAvailability(Base):
    __tablename__ = "catalog_movie_availability"

    tmdb_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    digital_on: Mapped[date | None] = mapped_column(Date)
    physical_on: Mapped[date | None] = mapped_column(Date)


class CatalogSeasonAvailability(Base):
    __tablename__ = "catalog_season_availability"

    series_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    season_number: Mapped[int] = mapped_column(Integer, primary_key=True)
    # Date of the finale, or the start of a later season when the finale is unknown.
    ready_on: Mapped[date] = mapped_column(Date)
    finale_known: Mapped[bool] = mapped_column(Boolean)


class CatalogEpisodeGroupPart(Base):
    """One part of a TMDB episode group: another way to split a series into
    seasons (decision 0002). Display only: members pick a part on the title
    page to fill in a season number; nothing is applied automatically.

    First and last episode are in TMDB's default numbering (Frieren's "Seasons"
    group: Season 2 = S1E29-S1E38). Empty when TMDB-Service has no episode
    groups (before its episode-groups change).
    """

    __tablename__ = "catalog_episode_group_part"

    part_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    series_id: Mapped[int] = mapped_column(BigInteger)
    group_id: Mapped[str] = mapped_column(String(64))
    group_name: Mapped[str | None] = mapped_column(Text)
    # TMDB's group type: 1 original air date, 2 absolute, 3 DVD, 4 digital,
    # 5 story arc, 6 production, 7 TV.
    group_type: Mapped[int | None] = mapped_column(SmallInteger)
    # TMDB allows fractional orders (108.5) to slot a part between two others.
    part_order: Mapped[float | None] = mapped_column(Double)
    name: Mapped[str | None] = mapped_column(Text)
    episode_count: Mapped[int | None] = mapped_column(Integer)
    first_season_number: Mapped[int | None] = mapped_column(Integer)
    first_episode_number: Mapped[int | None] = mapped_column(Integer)
    last_season_number: Mapped[int | None] = mapped_column(Integer)
    last_episode_number: Mapped[int | None] = mapped_column(Integer)
    air_date: Mapped[date | None] = mapped_column(Date)

    __table_args__ = (Index("ix_catalog_episode_group_part_series_id", "series_id"),)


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
