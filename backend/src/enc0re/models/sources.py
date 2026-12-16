"""Release sources and their sightings (docs/reference/contracts/release-source.md).

A release source is an adapter a manager registered. It authenticates with a
bearer token; only the token's SHA-256 is stored. A sighting is one tracker
item the source reported, kept exactly as submitted (raw name, adapter
evidence, external IDs) so it can be parsed and matched again later.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base

MATCH_STATUSES = ("pending", "matched", "unresolved", "ignored", "dismissed")

# What a source's sightings may do (docs/reference/contracts/release-source.md, "Trust"):
# trusted  records releases and completes claims;
# review   every sighting waits for a manager to confirm it;
# observe  records releases but never completes a claim and never asks for review.
SOURCE_MODES = ("trusted", "review", "observe")


class ReleaseSource(Base):
    __tablename__ = "release_source"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Stable slug, used in completion events and logs.
    name: Mapped[str] = mapped_column(String(32), unique=True)
    label: Mapped[str] = mapped_column(String(80))
    # One of SOURCE_MODES. Only `trusted` sources complete claims on their own.
    mode: Mapped[str] = mapped_column(String(16), default="review", server_default="review")
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Opaque adapter cursor, written in the same transaction as its batch.
    job_state: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    checkpoint: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    # The last batch the core accepted (the "last successful update").
    last_batch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_batch_size: Mapped[int | None] = mapped_column(Integer)

    __table_args__ = (CheckConstraint("mode IN ('trusted', 'review', 'observe')", name="mode"),)

    @property
    def trusted(self) -> bool:
        return self.mode == "trusted"


class Sighting(Base):
    __tablename__ = "sighting"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("release_source.id", ondelete="RESTRICT"))
    source_item_id: Mapped[str] = mapped_column(String(255))
    raw_name: Mapped[str] = mapped_column(String(512))
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    url: Mapped[str | None] = mapped_column(String(2048))
    # As the adapter sent them (contract shape), never rewritten by the core.
    evidence: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    external_ids: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    ingested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # Matching outcome (enc0re.matching). `match_reason` is a stable code.
    match_status: Mapped[str] = mapped_column(String(16), server_default="pending")
    match_reason: Mapped[str | None] = mapped_column(String(64))
    match_detail: Mapped[str | None] = mapped_column(Text)
    # Normalized evidence the matcher used (parser output merged with the adapter's).
    parsed: Mapped[Any | None] = mapped_column(JSONB)
    matched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    release_id: Mapped[int | None] = mapped_column(
        ForeignKey("release.id", ondelete="SET NULL"), index=True
    )
    # The active claim the sighting matched (completed, or held for review).
    claim_id: Mapped[int | None] = mapped_column(
        ForeignKey("claim.id", ondelete="SET NULL"), index=True
    )
    # A manager vouched for a sighting from a review-mode source: it is matched as
    # if the source were trusted (records the release, may complete a claim).
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    # A manager resolved it in review (enc0re.web.routes.review.resolve):
    # {"attributes", "title", "season"} applied over the parser's and the
    # adapter's evidence and the external IDs, plus "by" (user id) and
    # "confirms" (the resolution brought `confirmed_*`). Cleared with
    # `confirmed_*` when the source changes the item.
    resolved_evidence: Mapped[Any | None] = mapped_column(JSONB)
    # The review reason staff were last alerted about (enc0re.ops.send_review_alerts),
    # so a re-match that leaves the sighting in review for the same reason is quiet.
    review_alerted_reason: Mapped[str | None] = mapped_column(String(64))
    # Worker retries after an unexpected error.
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # The source said the item is gone (docs/scope/withdrawn-sightings.md). Kept
    # for history; a batch that sends the item again clears it.
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("source_id", "source_item_id"),
        CheckConstraint(
            "match_status IN ('pending', 'matched', 'unresolved', 'ignored', 'dismissed')",
            name="match_status",
        ),
        Index(
            "ix_sighting_pending",
            "next_attempt_at",
            "id",
            postgresql_where=text("match_status = 'pending'"),
        ),
        Index(
            "ix_sighting_unresolved",
            "id",
            postgresql_where=text("match_status = 'unresolved'"),
        ),
        Index(
            "ix_sighting_live",
            "source_id",
            "id",
            postgresql_where=text("withdrawn_at IS NULL"),
        ),
        Index(
            "ix_sighting_withdrawn_release",
            "release_id",
            postgresql_where=text("withdrawn_at IS NOT NULL"),
        ),
    )
