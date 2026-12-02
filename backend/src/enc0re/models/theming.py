"""Themes: a named palette plus optional CSS that managers offer to members."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base


class Theme(Base):
    __tablename__ = "theme"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    # enc0re.branding.Palette: partial -light/-dark token overrides.
    palette: Mapped[Any] = mapped_column(JSONB, server_default='{"light": {}, "dark": {}}')
    # Checked by enc0re.css.check_css before it is stored.
    css: Mapped[str] = mapped_column(Text, server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (Index("uq_theme_name_lower", func.lower(name), unique=True),)
