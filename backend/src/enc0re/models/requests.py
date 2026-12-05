"""Tracker requests (docs/scope/request-sources.md, release source contract 1.4).

A request is one item from a tracker's request list that a release source
reported: someone on the tracker asked for a title, maybe a variant, maybe
with a reward. Kept as submitted, like a sighting, and matched to a unit
(title, season, variant or "any variant") by the worker. Requests never touch
claims.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base

# As the tracker reports it: pending = a fill is waiting for the tracker's approval.
REQUEST_STATUSES = ("open", "pending", "filled")
REQUEST_MATCH_STATUSES = ("pending", "matched", "unresolved", "dismissed")


class TrackerRequest(Base):
    __tablename__ = "tracker_request"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("release_source.id", ondelete="RESTRICT"))
    source_item_id: Mapped[str] = mapped_column(String(255))
    name: Mapped[str] = mapped_column(String(512))
    url: Mapped[str | None] = mapped_column(String(2048))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(16))
    claimed_on_tracker: Mapped[bool | None] = mapped_column(Boolean)
    reward_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 2))
    reward_unit: Mapped[str | None] = mapped_column(String(16))
    # As the adapter sent them (contract shape), never rewritten by the core.
    evidence: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    external_ids: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # When the request last became open (first seen open, or reopened): one
    # `request.opened` event per opening.
    opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # When that opening was announced (or deliberately skipped); the worker sends
    # `request.opened` while this is older than `opened_at`.
    opened_announced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The source said the request is gone (deleted, or no longer the group's).
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Matching outcome. `match_reason` is a stable code, as for sightings.
    match_status: Mapped[str] = mapped_column(String(16), server_default="pending")
    match_reason: Mapped[str | None] = mapped_column(String(64))
    match_detail: Mapped[str | None] = mapped_column(Text)
    parsed: Mapped[Any | None] = mapped_column(JSONB)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)

    # The unit it asks for. variant_key NULL = any variant of the title or season.
    media_type: Mapped[str | None] = mapped_column(String(8))
    tmdb_id: Mapped[int | None] = mapped_column(BigInteger)
    season_number: Mapped[int | None] = mapped_column(Integer)
    episode_number: Mapped[int | None] = mapped_column(Integer)
    variant_key: Mapped[str | None] = mapped_column(String(255))
    # A manager's answer for an unmatched request: {"media_type", "tmdb_id",
    # "season_number"}. Kept across tracker updates; matching uses it first.
    title_set: Mapped[Any | None] = mapped_column(JSONB)
    title_set_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    dismissed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dismissed_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))

    # The first counting release on the unit published after the request.
    fulfilled_release_id: Mapped[int | None] = mapped_column(
        ForeignKey("release.id", ondelete="SET NULL")
    )
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("source_id", "source_item_id"),
        CheckConstraint("status IN ('open', 'pending', 'filled')", name="status"),
        CheckConstraint(
            "match_status IN ('pending', 'matched', 'unresolved', 'dismissed')",
            name="match_status",
        ),
        Index(
            "ix_tracker_request_pending",
            "next_attempt_at",
            "id",
            postgresql_where=text("match_status = 'pending'"),
        ),
        Index("ix_tracker_request_unit", "media_type", "tmdb_id", "season_number"),
        Index(
            "ix_tracker_request_live",
            "source_id",
            "id",
            postgresql_where=text("withdrawn_at IS NULL"),
        ),
    )
