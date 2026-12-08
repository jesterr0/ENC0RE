"""Requests to remove a movie from the group's Suggestions."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base

# Only one pending request or current exclusion can exist for a movie at a time.
ACTIVE_REMOVAL = "decision IS NULL OR (decision = 'approved' AND restored_at IS NULL)"


class SuggestionRemovalRequest(Base):
    __tablename__ = "suggestion_removal_request"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Catalog refreshes swap tables, so keep a title snapshot and use no catalog FK.
    tmdb_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(String(500))
    requested_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    decision: Mapped[str | None] = mapped_column(String(10))
    reviewed_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    restored_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("decision IN ('approved', 'dismissed')", name="decision"),
        Index(
            "uq_suggestion_removal_active",
            tmdb_id,
            unique=True,
            postgresql_where=text(ACTIVE_REMOVAL),
        ),
    )
