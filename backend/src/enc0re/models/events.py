"""Transactional outbox for consumer events (docs/reference/contracts/completion-event.md).

An event row is inserted in the same transaction as the claim transition, so
a committed completion always has its event and a rolled-back one never does.
The worker delivers each event to every enabled consumer subscribed to its
type, one `outbox_delivery` row per (event, consumer), retrying with backoff.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from enc0re.db import Base

DELIVERY_STATUSES = ("pending", "delivered", "failed")


class OutboxEvent(Base):
    __tablename__ = "outbox_event"

    # The stable event_id consumers deduplicate on.
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    type: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    claim_id: Mapped[int | None] = mapped_column(
        ForeignKey("claim.id", ondelete="SET NULL"), index=True
    )
    payload: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (Index("ix_outbox_event_created_at", "created_at"),)


class Consumer(Base):
    """A completion consumer the worker has seen enabled. It receives events from first_seen_at."""

    __tablename__ = "consumer"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)


class ConsumerSubscription(Base):
    """An event type a consumer receives, and since when (its stream for that type starts here).

    The worker adds a row when a consumer's registration starts naming a type
    and deletes it when it stops, so subscribing again starts a fresh stream.
    """

    __tablename__ = "consumer_subscription"

    consumer: Mapped[str] = mapped_column(
        ForeignKey("consumer.name", ondelete="CASCADE"), primary_key=True
    )
    event_type: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class OutboxDelivery(Base):
    __tablename__ = "outbox_delivery"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("outbox_event.id", ondelete="CASCADE"))
    consumer: Mapped[str] = mapped_column(ForeignKey("consumer.name", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        UniqueConstraint("event_id", "consumer"),
        CheckConstraint("status IN ('pending', 'delivered', 'failed')", name="status"),
        Index(
            "ix_outbox_delivery_due",
            "next_attempt_at",
            postgresql_where=text("status = 'pending'"),
        ),
    )
