"""Warnings and errors recorded from Encore's processes and from extensions (enc0re.logs)."""

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base


class LogEntry(Base):
    __tablename__ = "log_entry"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # First and latest occurrence; identical entries within a minute share a row.
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    repeat_count: Mapped[int] = mapped_column(Integer, server_default="1")
    # Python's numeric level: 30 warning, 40 error, 50 critical.
    level: Mapped[int] = mapped_column(SmallInteger)
    # "web", "worker", or the name of the extension that reported it.
    component: Mapped[str] = mapped_column(String(64))
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("release_source.id", ondelete="CASCADE")
    )
    logger: Mapped[str] = mapped_column(String(128))
    message: Mapped[str] = mapped_column(Text)
    traceback: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (
        Index("ix_log_entry_at", at.desc()),
        Index("ix_log_entry_level_at", "level", at.desc()),
        Index("ix_log_entry_component_at", "component", at.desc()),
    )
