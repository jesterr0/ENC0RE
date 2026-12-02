"""Completion event delivery (docs/contracts/completion-event.md).

Consumers are Python callables registered as entry points in the group
`claims.consumers` and enabled by name in CLAIMS_CONSUMERS. The worker:

1. records each enabled consumer in `consumer` (first_seen_at is where its
   event stream starts),
2. creates one `outbox_delivery` row per (event, consumer), and
3. calls the consumer for due deliveries, each in its own transaction with
   the delivery row locked FOR UPDATE SKIP LOCKED, so parallel workers never
   deliver the same row at the same time.

Delivery is at least once: a crash after the consumer returned but before
the commit delivers the event again. Consumers deduplicate on event_id.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from importlib.metadata import entry_points

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from claims.config import get_config
from claims.db import session_scope
from claims.models import Consumer, OutboxDelivery, OutboxEvent

log = logging.getLogger("claims.events")

ENTRY_POINT_GROUP = "claims.consumers"
MAX_ATTEMPTS = 20
BASE_DELAY = timedelta(seconds=30)
MAX_DELAY = timedelta(hours=6)
BATCH = 100

Deliver = Callable[[dict], None]

# In-process registrations (tests, or a deployment wiring a consumer in code).
# These are enabled without being listed in CLAIMS_CONSUMERS.
_registered: dict[str, Deliver] = {}


def register_consumer(name: str, deliver: Deliver) -> None:
    _registered[name] = deliver


def unregister_consumer(name: str) -> None:
    _registered.pop(name, None)


def enabled_names() -> list[str]:
    listed = [n.strip() for n in get_config().consumers.split(",") if n.strip()]
    return sorted(set(listed) | set(_registered))


def load_consumers() -> tuple[dict[str, Deliver], dict[str, str]]:
    """(loaded consumers, {name: problem}) for every enabled name."""
    loaded: dict[str, Deliver] = dict(_registered)
    problems: dict[str, str] = {}
    wanted = [n for n in enabled_names() if n not in loaded]
    if wanted:
        available = {ep.name: ep for ep in entry_points(group=ENTRY_POINT_GROUP)}
        for name in wanted:
            ep = available.get(name)
            if ep is None:
                problems[name] = f"Not installed: no entry point {name!r} in {ENTRY_POINT_GROUP}."
                continue
            try:
                loaded[name] = ep.load()
            except Exception as exc:
                problems[name] = f"Failed to load: {type(exc).__name__}: {exc}"
    return loaded, problems


def retry_delay(attempts: int) -> timedelta:
    return min(BASE_DELAY * (2 ** max(attempts - 1, 0)), MAX_DELAY)


def _fan_out(db: Session, names: list[str]) -> None:
    if names:
        db.execute(
            text(
                """
                INSERT INTO outbox_delivery (event_id, consumer)
                SELECT e.id, c.name
                FROM outbox_event e JOIN consumer c ON e.created_at >= c.first_seen_at
                WHERE c.name = ANY(:names)
                ON CONFLICT (event_id, consumer) DO NOTHING
                """
            ),
            {"names": names},
        )


def _note_problems(db: Session, problems: dict[str, str]) -> None:
    for name, problem in problems.items():
        db.execute(insert(Consumer).values(name=name).on_conflict_do_nothing())
        db.execute(
            update(Consumer)
            .where(Consumer.name == name)
            .values(last_error=problem, last_error_at=func.now())
        )


def ensure_consumers() -> dict[str, Deliver]:
    """Record every enabled consumer (its stream starts now) and note load problems.

    The worker calls this at the start of each iteration, before matching, so
    a consumer enabled before a completion receives that completion's event.
    """
    consumers, problems = load_consumers()
    with session_scope() as db:
        _note_problems(db, problems)
        for name in consumers:
            db.execute(insert(Consumer).values(name=name).on_conflict_do_nothing())
    return consumers


@dataclass
class DeliveryStats:
    delivered: int = 0
    failed: int = 0


def _deliver_one(delivery_id: int, consumers: dict[str, Deliver]) -> bool | None:
    """True delivered, False failed, None skipped (locked or no longer due)."""
    with session_scope() as db:
        row = db.execute(
            select(OutboxDelivery, OutboxEvent.payload)
            .join(OutboxEvent, OutboxEvent.id == OutboxDelivery.event_id)
            .where(OutboxDelivery.id == delivery_id, OutboxDelivery.status == "pending")
            .with_for_update(of=OutboxDelivery, skip_locked=True)
        ).first()
        if row is None:
            return None
        delivery, payload = row
        consumer = db.get(Consumer, delivery.consumer)
        delivery.attempts += 1
        try:
            consumers[delivery.consumer](payload)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:2000]
            log.warning("delivery %s to %s failed: %s", delivery_id, delivery.consumer, error)
            delivery.last_error = error
            consumer.last_error, consumer.last_error_at = error, func.now()
            if delivery.attempts >= MAX_ATTEMPTS:
                delivery.status = "failed"
            else:
                delivery.next_attempt_at = func.now() + retry_delay(delivery.attempts)
            return False
        delivery.status = "delivered"
        delivery.delivered_at = func.now()
        delivery.last_error = None
        consumer.last_success_at = func.now()
        return True


def deliver_due(limit: int = BATCH) -> DeliveryStats:
    consumers = ensure_consumers()
    with session_scope() as db:
        _fan_out(db, sorted(consumers))
        due = list(
            db.scalars(
                select(OutboxDelivery.id)
                .join(OutboxEvent, OutboxEvent.id == OutboxDelivery.event_id)
                .where(
                    OutboxDelivery.status == "pending",
                    OutboxDelivery.next_attempt_at <= func.now(),
                    OutboxDelivery.consumer.in_(list(consumers)),
                )
                # A claim's events go out in creation order.
                .order_by(OutboxEvent.created_at, OutboxDelivery.id)
                .limit(limit)
            )
        )
    stats = DeliveryStats()
    for delivery_id in due:
        result = _deliver_one(delivery_id, consumers)
        if result is True:
            stats.delivered += 1
        elif result is False:
            stats.failed += 1
    return stats


def retry_delivery(db: Session, delivery_id: int) -> bool:
    """A manager retries a failed (or waiting) delivery now."""
    result = db.execute(
        update(OutboxDelivery)
        .where(OutboxDelivery.id == delivery_id, OutboxDelivery.status != "delivered")
        .values(status="pending", attempts=0, next_attempt_at=func.now())
    )
    return result.rowcount == 1
