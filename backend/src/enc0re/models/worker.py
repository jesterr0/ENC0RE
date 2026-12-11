"""Latest heartbeat and completed core pass for this installation."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base


class WorkerStatus(Base):
    __tablename__ = "worker_status"

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_pass_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    tasks: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    requests: Mapped[dict[str, str]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))

    __table_args__ = (CheckConstraint("id = 1", name="singleton"),)


class ExtensionStatus(Base):
    """What an extension last reported about itself (docs/reference/contracts/extension-status.md)."""

    __tablename__ = "extension_status"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("release_source.id", ondelete="CASCADE"))
    key: Mapped[str] = mapped_column(String(64))
    label: Mapped[str] = mapped_column(String(80))
    state: Mapped[str] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(Text)
    # Seconds after reported_at that the report stops counting; then it reads "down".
    ttl_seconds: Mapped[int] = mapped_column(Integer)
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("source_id", "key"),
        CheckConstraint("state IN ('ok', 'degraded', 'down')", name="state"),
    )
