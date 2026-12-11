"""Consumer event delivery (docs/reference/contracts/completion-event.md).

A consumer is an extension (enc0re.extensions, docs/reference/contracts/extensions.md)
with the `completion_consumer` capability, enabled by its ID in
ENC0RE_EXTENSIONS. Its consumer name is the extension ID. The worker:

1. records each enabled consumer in `consumer`, and the event types it names
   in `consumer_subscription` (first_seen_at is where its stream of that type
   starts; contract 1.0 consumers get `claim.completed` only),
2. creates one `outbox_delivery` row per (event, subscribed consumer), and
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

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from enc0re import extensions
from enc0re.db import session_scope
from enc0re.event_types import DEFAULT_EVENTS
from enc0re.models import Consumer, ConsumerSubscription, OutboxDelivery, OutboxEvent

log = logging.getLogger("enc0re.events")

MAX_ATTEMPTS = 20
BASE_DELAY = timedelta(seconds=30)
MAX_DELAY = timedelta(hours=6)
BATCH = 100

Deliver = Callable[[dict], None]

# In-process registrations (tests, or a deployment wiring a consumer in code).
# These are enabled without being listed in ENC0RE_EXTENSIONS.
_registered: dict[str, tuple[Deliver, tuple[str, ...]]] = {}


def register_consumer(
    name: str, deliver: Deliver, events: tuple[str, ...] | list[str] = DEFAULT_EVENTS
) -> None:
    _registered[name] = (deliver, tuple(events))


def unregister_consumer(name: str) -> None:
    _registered.pop(name, None)


def _consumer_statuses() -> list[extensions.Status]:
    """Enabled extensions that are (or may be, when unreadable) consumers."""
    return [
        s
        for s in extensions.inspect()
        if s.extension is None or "completion_consumer" in s.extension.capabilities
    ]


def enabled_names(statuses: list[extensions.Status] | None = None) -> list[str]:
    statuses = _consumer_statuses() if statuses is None else statuses
    return sorted({s.id for s in statuses} | set(_registered))


def load_consumers() -> tuple[dict[str, Deliver], dict[str, str]]:
    """(loaded consumers, {name: problem}) for every enabled consumer."""
    loaded: dict[str, Deliver] = {name: deliver for name, (deliver, _) in _registered.items()}
    problems: dict[str, str] = {}
    for status in _consumer_statuses():
        if status.id in loaded:
            continue
        if not status.ok:
            problems[status.id] = "; ".join(status.problems)
            continue
        target = status.extension.capabilities["completion_consumer"].target
        try:
            loaded[status.id] = extensions.load_target(target)
        except Exception as exc:
            problems[status.id] = f"Failed to load {target}: {type(exc).__name__}: {exc}"
    return loaded, problems


def subscriptions() -> dict[str, tuple[str, ...]]:
    """Event types each enabled consumer names (whether or not it loads)."""
    subs = {
        s.id: s.extension.capabilities["completion_consumer"].events
        for s in _consumer_statuses()
        if s.extension is not None and "completion_consumer" in s.extension.capabilities
    }
    subs.update({name: events for name, (_, events) in _registered.items()})
    return subs


def retry_delay(attempts: int) -> timedelta:
    return min(BASE_DELAY * (2 ** max(attempts - 1, 0)), MAX_DELAY)


def _fan_out(db: Session, names: list[str]) -> None:
    if names:
        db.execute(
            text(
                """
                INSERT INTO outbox_delivery (event_id, consumer)
                SELECT e.id, s.consumer
                FROM outbox_event e
                JOIN consumer_subscription s
                  ON s.event_type = e.type AND e.created_at >= s.first_seen_at
                WHERE s.consumer = ANY(:names)
                ON CONFLICT (event_id, consumer) DO NOTHING
                """
            ),
            {"names": names},
        )


DELIVERY_ERROR = "Completion delivery failed. See the worker logs."
CONSUMER_ERROR = "Completion consumer reported a problem. See the worker logs."


def _note_problems(db: Session, problems: dict[str, str]) -> None:
    for name, problem in problems.items():
        log.warning("consumer %s is unavailable: %s", name, problem)
        db.execute(insert(Consumer).values(name=name).on_conflict_do_nothing())
        db.execute(
            update(Consumer)
            .where(Consumer.name == name)
            .values(last_error=CONSUMER_ERROR, last_error_at=func.now())
        )


def _sync_subscriptions(db: Session, name: str, events: tuple[str, ...]) -> None:
    """Start a stream for each newly named type; drop types no longer named."""
    for event_type in events:
        db.execute(
            insert(ConsumerSubscription)
            .values(consumer=name, event_type=event_type)
            .on_conflict_do_nothing()
        )
    db.execute(
        delete(ConsumerSubscription).where(
            ConsumerSubscription.consumer == name,
            ConsumerSubscription.event_type.not_in(events),
        )
    )


def ensure_consumers() -> dict[str, Deliver]:
    """Record every enabled consumer and its event types (streams start now); note problems.

    The worker calls this at the start of each iteration, before matching, so
    a consumer enabled before a completion receives that completion's event.
    """
    consumers, problems = load_consumers()
    subs = subscriptions()
    with session_scope() as db:
        _note_problems(db, problems)
        for name in consumers:
            db.execute(insert(Consumer).values(name=name).on_conflict_do_nothing())
            _sync_subscriptions(db, name, subs.get(name, DEFAULT_EVENTS))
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
            delivery.last_error = DELIVERY_ERROR
            consumer.last_error, consumer.last_error_at = CONSUMER_ERROR, func.now()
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
