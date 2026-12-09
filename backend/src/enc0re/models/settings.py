"""Instance settings and variant profiles: group rules persisted in the database."""

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base


class InstanceSetting(Base):
    __tablename__ = "instance_setting"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )
    updated_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )


class VariantProfile(Base):
    """Immutable, versioned variant profile. The highest version is current."""

    __tablename__ = "variant_profile"

    version: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    definition: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )


class CustomQualifierValue(Base):
    """A qualifier value (a cut, say) a member typed in when claiming, outside the
    profile's own list. Merged into the loaded profile; never part of a stored
    profile version (docs/reference/decisions/0006-custom-qualifier-values.md)."""

    __tablename__ = "custom_qualifier_value"
    __table_args__ = (UniqueConstraint("qualifier_key", "value_key"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    qualifier_key: Mapped[str] = mapped_column(String(32))
    value_key: Mapped[str] = mapped_column(String(32))
    label: Mapped[str] = mapped_column(String(40))
    aliases: Mapped[Any] = mapped_column(JSONB, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_by_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("app_user.id", ondelete="SET NULL")
    )
