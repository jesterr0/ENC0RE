"""Contribution module: the points ledger and each member's last standing.

docs/reference/decisions/0004-contribution.md. One ledger entry per completed claim
(unique), plus manual adjustments. Active points are summed at read time over
the window, so changing the window applies to everyone at once.
"""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base

ENTRY_KINDS = ("claim", "adjustment")
# What a manual adjustment is for; shown beside its reason. None: uncategorised.
ADJUSTMENT_CATEGORIES = ("bonus", "correction", "carry_over", "other")
STANDINGS = ("on_track", "at_risk", "below", "new")


class ContributionEntry(Base):
    __tablename__ = "contribution_entry"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    # One entry per claim: a replayed or racing completion can't award twice.
    claim_id: Mapped[int | None] = mapped_column(ForeignKey("claim.id"), unique=True)
    # None: "needs value" (a season without an episode count); counts as 0.
    points: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    episodes: Mapped[int | None] = mapped_column(Integer)
    # The label of the rule that valued it.
    rule: Mapped[str | None] = mapped_column(String(60))
    earned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # Adjustments and values set by hand carry a reason and their manager.
    reason: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(16))
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("kind IN ('claim', 'adjustment')", name="kind"),
        CheckConstraint(
            "(kind = 'claim' AND claim_id IS NOT NULL)"
            " OR (kind = 'adjustment' AND claim_id IS NULL AND points IS NOT NULL)",
            name="kind_fields",
        ),
        CheckConstraint(
            "category IS NULL OR (kind = 'adjustment'"
            " AND category IN ('bonus', 'correction', 'carry_over', 'other'))",
            name="category",
        ),
        Index("ix_contribution_entry_member_earned", "member_id", "earned_at"),
    )


class ContributionStanding(Base):
    """A member's status as the worker last computed it, for "once per change"
    notices: a change resets `notice_dismissed`."""

    __tablename__ = "contribution_standing"

    member_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(16))
    since: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    notice_dismissed: Mapped[bool] = mapped_column(default=False, server_default="false")

    __table_args__ = (
        CheckConstraint("status IN ('on_track', 'at_risk', 'below', 'new')", name="status"),
    )
