"""Latest heartbeat and completed core pass for this installation."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, SmallInteger, text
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
