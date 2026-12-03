"""Tools module: tools, their versioned releases, and members' acknowledgments
(docs/scope/tools.md)."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base


class Tool(Base):
    __tablename__ = "tool"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    # Markdown source; rendered on read (enc0re.markdown).
    description: Mapped[str] = mapped_column(Text, server_default="")
    download_url: Mapped[str | None] = mapped_column(String(500))
    position: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("uq_tool_name_lower", func.lower(name), unique=True),)


class ToolRelease(Base):
    """One version of a tool. The newest (highest id) is the one members confirm."""

    __tablename__ = "tool_release"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tool_id: Mapped[int] = mapped_column(ForeignKey("tool.id", ondelete="CASCADE"))
    version: Mapped[str] = mapped_column(String(50))
    changelog: Mapped[str] = mapped_column(Text)
    important: Mapped[bool] = mapped_column(default=False, server_default="false")
    # Carried in the tool.released event; announcers skip a release with False.
    announce: Mapped[bool] = mapped_column(default=True, server_default="true")
    author_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    edited_by: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="SET NULL"))

    __table_args__ = (
        UniqueConstraint("tool_id", "version"),
        Index("ix_tool_release_tool_id_id", "tool_id", "id"),
    )


class ToolAck(Base):
    """A member confirming they run a release. Up to date while it is the newest:
    a new release unchecks everyone without touching these rows."""

    __tablename__ = "tool_ack"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    member_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    tool_id: Mapped[int] = mapped_column(ForeignKey("tool.id", ondelete="CASCADE"))
    release_id: Mapped[int] = mapped_column(
        ForeignKey("tool_release.id", ondelete="CASCADE"), index=True
    )
    acked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("member_id", "tool_id"),)
