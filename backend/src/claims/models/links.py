"""One-time links issued by managers: invites and password resets.

The link URL carries a random token; only its SHA-256 is stored. A link is
redeemed at most once: redemption is a single conditional UPDATE, so two
concurrent redemptions cannot both succeed.
"""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from claims.db import Base

LINK_KINDS = ("invite", "password_reset")


class AccessLink(Base):
    __tablename__ = "access_link"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # invite: the role the new account gets.
    role: Mapped[str | None] = mapped_column(String(16))
    # password_reset: the account whose password is reset.
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), index=True
    )
    note: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("app_user.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_by_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("kind IN ('invite', 'password_reset')", name="kind"),
        CheckConstraint(
            "(kind = 'invite' AND role IN ('manager', 'member') AND user_id IS NULL)"
            " OR (kind = 'password_reset' AND role IS NULL AND user_id IS NOT NULL)",
            name="target",
        ),
    )

    def status(self, now: datetime) -> str:
        if self.used_at:
            return "used"
        if self.revoked_at:
            return "revoked"
        if self.expires_at <= now:
            return "expired"
        return "pending"
