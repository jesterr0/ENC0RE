"""Member labels: manager-defined tags shown next to usernames (docs/scope/member-labels.md).

Labels are not permissions: `app_user.role` stays the only thing that grants access.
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
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base


class MemberLabel(Base):
    __tablename__ = "member_label"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # For custom CSS (`data-labels`, `data-label`); follows the name.
    slug: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(32))
    color: Mapped[str] = mapped_column(String(7))
    # A name from enc0re.labels.ICONS, or None.
    icon: Mapped[str | None] = mapped_column(String(32))
    # The username takes this colour (first such label by position).
    colors_name: Mapped[bool] = mapped_column(default=False, server_default="false")
    # False: only managers see it.
    visible: Mapped[bool] = mapped_column(default=True, server_default="true")
    position: Mapped[int] = mapped_column(Integer)
    # Contribution (decision 0004, part 2 of the scope): a minimum override for
    # members with this label (the lowest of a member's overrides wins), or exempt.
    min_points: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    exempt: Mapped[bool] = mapped_column(default=False, server_default="false")
    # Forum (docs/scope/forum.md, decision 1): members with this label moderate it.
    forum_moderator: Mapped[bool] = mapped_column(default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("uq_member_label_name_lower", func.lower(name), unique=True),
        CheckConstraint("color ~ '^#[0-9a-f]{6}$'", name="color"),
        CheckConstraint("min_points IS NULL OR min_points >= 0", name="min_points"),
    )


class MemberLabelAssignment(Base):
    __tablename__ = "member_label_assignment"

    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    label_id: Mapped[int] = mapped_column(
        ForeignKey("member_label.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    assigned_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    assigned_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
