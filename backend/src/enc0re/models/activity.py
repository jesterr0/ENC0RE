"""Manager activity log (docs/scope/activity-log.md).

Append-only: `enc0re.activity.record()` adds rows in the caller's transaction,
nothing updates or deletes them. Actor and target names are copied as text so
an entry still reads right after a rename or a deleted account.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base


class ActivityEntry(Base):
    __tablename__ = "activity_entry"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    actor_name: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(48))
    target_type: Mapped[str] = mapped_column(String(24))
    target_id: Mapped[int | None] = mapped_column(BigInteger)
    target_label: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")

    __table_args__ = (
        Index("ix_activity_entry_at", "at"),
        Index("ix_activity_entry_target", "target_type", "target_id", "at"),
        Index("ix_activity_entry_actor", "actor_id", "at"),
    )
