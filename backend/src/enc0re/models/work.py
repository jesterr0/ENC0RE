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

from enc0re.db import Base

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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    renewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Fixed when the claim is created or renewed, from the lifetime in effect then,
    # so changing the group's lifetime applies prospectively. NULL never expires.
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When the owner was sent the expiry reminder for the current deadline;
    # cleared when the deadline moves (renew, extend).
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    closed_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    close_reason: Mapped[str | None] = mapped_column(Text)
    # Completion evidence (enc0re.matching.complete). Manual completions may
    # have no release or sighting; closed_by_id and close_reason say who and why.
    completion_mode: Mapped[str | None] = mapped_column(String(16))
    completed_release_id: Mapped[int | None] = mapped_column(
        ForeignKey("release.id", ondelete="SET NULL", use_alter=True)
    )
    completed_sighting_id: Mapped[int | None] = mapped_column(
        ForeignKey("sighting.id", ondelete="SET NULL", use_alter=True)
    )
    completion_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completion_request_reason: Mapped[str | None] = mapped_column(Text)
    completion_request_url: Mapped[str | None] = mapped_column(Text)
    # The owner's private notes; nobody else reads them, managers included.
    notes: Mapped[str | None] = mapped_column(Text)

    def clear_completion_request(self) -> None:
        self.completion_requested_at = None
        self.completion_request_reason = None
        self.completion_request_url = None

    __table_args__ = (
        CheckConstraint("state IN ('active', 'completed', 'canceled', 'expired')", name="state"),
        CheckConstraint(
            "completion_mode IS NULL OR completion_mode IN ('automatic', 'manual')",
            name="completion_mode",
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
        Index(
            "ix_claim_active_expiry",
            "expires_at",
            postgresql_where=text("state = 'active' AND expires_at IS NOT NULL"),
        ),
    )


CLAIM_EVENT_KINDS = (
    "created",
    "renewed",
    "extended",
    "canceled",
    "expired",
    "completed",
    "withdrawn",
    "edited",
)


class ClaimEvent(Base):
    """Append-only audit trail of a claim: who did what, when, and why."""

    __tablename__ = "claim_event"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claim.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))
    # NULL for the worker (expiry).
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    reason: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "kind IN ('created', 'renewed', 'extended', 'canceled', 'expired', 'completed',"
            " 'withdrawn', 'edited')",
            name="kind",
        ),
    )


class Release(Base):
    """The work observed: one release of a unit of work and variant.

    Several sightings (from one or more sources) can point at one release. A
    release seen through sightings is identified by `name_key`, its normalized
    release name. Rows without a name predate milestone 3.
    """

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
    # Raw name of the first sighting, and its normalized form (the identity).
    name: Mapped[str | None] = mapped_column(String(512))
    name_key: Mapped[str | None] = mapped_column(String(512))
    group_tag: Mapped[str | None] = mapped_column(String(64))
    # Earliest reported publication time over its sightings.
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("media_type IN ('movie', 'tv')", name="media_type"),
        Index("uq_release_name_key", "name_key", unique=True),
        Index(
            "ix_release_work",
            "media_type",
            "tmdb_id",
            text("coalesce(season_number, -1)"),
            "variant_key",
        ),
    )


class HiddenSuggestion(Base):
    """A unit of work one member chose not to see in Suggestions (undo deletes it)."""

    __tablename__ = "hidden_suggestion"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    media_type: Mapped[str] = mapped_column(String(8))
    tmdb_id: Mapped[int] = mapped_column(BigInteger)
    season_number: Mapped[int | None] = mapped_column(Integer)
    variant_key: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("media_type IN ('movie', 'tv')", name="media_type"),
        Index(
            "uq_hidden_suggestion_work",
            "user_id",
            "media_type",
            "tmdb_id",
            text("coalesce(season_number, -1)"),
            "variant_key",
            unique=True,
        ),
    )


class TitleBlock(Base):
    """A manager's block on new claims for a title, or one season of a series
    (docs/scope/blocked-titles.md). season_number NULL blocks the whole title.
    No foreign key to the catalog: a refresh swaps its tables."""

    __tablename__ = "title_block"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    media_type: Mapped[str] = mapped_column(String(8))
    tmdb_id: Mapped[int] = mapped_column(BigInteger)
    season_number: Mapped[int | None] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(Text)
    blocked_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    blocked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("media_type IN ('movie', 'tv')", name="media_type"),
        CheckConstraint("season_number IS NULL OR media_type = 'tv'", name="season_only_for_tv"),
        Index(
            "uq_title_block_work",
            "media_type",
            "tmdb_id",
            text("coalesce(season_number, -1)"),
            unique=True,
        ),
    )
