"""Claims and releases.

A unit of work is (media_type, tmdb_id, season_number, variant_key). Movies use
season_number NULL. variant_key is the canonical string built from the claimable
attributes of the group's variant profile (see PROJECT_PLAN.md, "Claim uniqueness").

Milestone 1 creates these tables so Browse can compute availability. Claim
creation arrives in milestone 2; sightings and matching extend Release in
milestone 3.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from claims.db import Base

CLAIM_STATES = ("active", "completed", "canceled", "expired")


class Claim(Base):
    __tablename__ = "claim"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    member_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="RESTRICT"), index=True
    )
    media_type: Mapped[str] = mapped_column(String(8))
    tmdb_id: Mapped[int] = mapped_column(BigInteger)
    season_number: Mapped[int | None] = mapped_column(Integer)
    variant_key: Mapped[str] = mapped_column(String(255))
    profile_version: Mapped[int] = mapped_column(Integer, server_default="1")
    # Display name at claim time, so history stays readable if the title
    # leaves the catalog.
    title_snapshot: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(16), server_default="active")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    renewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    close_reason: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(
            "state IN ('active', 'completed', 'canceled', 'expired')", name="state"
        ),
        CheckConstraint("media_type IN ('movie', 'tv')", name="media_type"),
        CheckConstraint(
            "(media_type = 'movie' AND season_number IS NULL)"
            " OR (media_type = 'tv' AND season_number IS NOT NULL)",
            name="scope",
        ),
        # One active claim per unit of work.
        Index(
            "uq_claim_active_work",
            "media_type",
            "tmdb_id",
            text("coalesce(season_number, -1)"),
            "variant_key",
            unique=True,
            postgresql_where=text("state = 'active'"),
        ),
    )


class Release(Base):
    """A release observed for a unit of work (extended with sightings in milestone 3)."""

    __tablename__ = "release"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8))
    tmdb_id: Mapped[int] = mapped_column(BigInteger)
    season_number: Mapped[int | None] = mapped_column(Integer)
    variant_key: Mapped[str] = mapped_column(String(255))
    title_snapshot: Mapped[str] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("media_type IN ('movie', 'tv')", name="media_type"),
        Index(
            "ix_release_work",
            "media_type",
            "tmdb_id",
            text("coalesce(season_number, -1)"),
            "variant_key",
        ),
    )
