# Scope: claim lifecycle events for extensions

Status: **built** 2026-12-03 (completion consumer contract 1.1; `docs/contracts/completion-event.md` is the reference). As built: `claim.canceled` carries `cancellation {actor, reason}`, `claim.renewed` carries `renewal {mode: renewed|extended, actor, reason}`, every event's `claim` gained `expires_at`, and a consumer's stream of each type starts when the worker first sees it named (`consumer_subscription`).

## Problem

Extensions hear about one thing: `claim.completed`. A tracker integration that wants to react when work is claimed or dropped (mark a tracker request as being worked on, announce a claim to a chat room, release that mark again) can't.

## Proposal

New events, written in the same transaction as the change, delivered with the same guarantees (at least once, stable `event_id`, retries, managers see failures):

| Event | When | Extra fields |
| --- | --- | --- |
| `claim.created` | A member claims a variant | `claim` (as in `claim.completed`) |
| `claim.canceled` | Member cancels, or a manager releases it | `actor`, `reason` (manager's text, `null` for the member's own cancel) |
| `claim.expired` | The lifetime passed without renewal | — |
| `claim.renewed` | Member renews, or a manager extends | `actor`, `expires_at` |

**Subscribing.** Today every consumer gets every event, and all events are `claim.completed`; sending new types to existing consumers could break them. So consumers opt in:

```python
"completion_consumer": {"contract": "1.1", "deliver": "pkg.consumer:deliver",
                        "events": ["claim.completed", "claim.created", "claim.canceled"]}
```

- Contract 1.1 is additive. A consumer declaring 1.0, or leaving out `events`, keeps receiving only `claim.completed`. The test kit gains sample events for each type.
- Later modules publish through the same mechanism (`post.published` from the posts module, `contribution.status_changed`), each added to the list a consumer may name.
- The capability keeps its name `completion_consumer` for compatibility; the docs call it an "event consumer".
- Starting point unchanged: a consumer gets events created after it was first seen.

## Out of scope

Webhooks to arbitrary URLs from the core (a small consumer extension can do that), event history replay for new consumers.

## Tests

Each transition writes exactly one event in its transaction; a rolled-back claim writes none; a 1.0 consumer never receives the new types; subscriptions are honoured per consumer; ordering per claim (created before canceled/completed); upgrade check still loads 1.0 adapters; test kit's consumer checks cover the new types.

## Estimate

1–2 days.
