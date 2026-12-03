# Completion consumer contract 1.1

Status: **stable**. Changes follow the [compatibility](extensions.md#compatibility) and [deprecation](extensions.md#deprecation-policy) policy. Check a consumer with `ConsumerChecks` from the test kit in `adapters/testkit`.

A completion consumer (an "event consumer" since 1.1) is trusted server software installed next to the core. It reacts to what happens to claims: completed (posting to a tracker, updating a credit sheet) and, since 1.1, created, canceled, expired and renewed (marking a tracker request as being worked on, announcing work to a chat room). It never changes claims.

| Version | Change |
| --- | --- |
| 1.1 | The registration may name the `events` it receives. New event types `claim.created`, `claim.canceled`, `claim.expired`, `claim.renewed`. `claim.expires_at` added to every event. |
| 1.0 | `claim.completed`. |

## Registration

A consumer is an extension with the `completion_consumer` capability, registered through the `enc0re.extensions` entry point (`extensions.md`), which names its `deliver` function:

```python
"capabilities": {"completion_consumer": {"contract": "1.0", "deliver": "my_package.consumer:deliver"}}
```

The operator enables it explicitly by extension ID, `ENC0RE_EXTENSIONS=my-consumer,other`. Installed but unlisted extensions are not loaded. The consumer's name is its extension ID. An enabled consumer that is not installed, is incompatible or lacks a required setting is not loaded; `enc0re check` fails, and managers see it as failing on **Releases → Deliveries**.

The callable signature is `deliver(event: dict) -> None`. Returning means delivered. Raising means failed; the worker retries later.

### Choosing events (1.1)

A consumer receives only the event types it names:

```python
"capabilities": {"completion_consumer": {
    "contract": "1.1",
    "deliver": "my_package.consumer:deliver",
    "events": ["claim.completed", "claim.created", "claim.canceled"],
}}
```

- Without `events`, a consumer receives `claim.completed` only. That is all a 1.0 consumer ever receives, so 1.0 consumers keep working unchanged.
- Naming a type added in 1.1 needs `"contract": "1.1"`. An unknown type, an empty list, or a type named twice is refused at startup (`enc0re check`).
- A consumer's stream of each type starts when the worker first sees it named. Removing a type stops new deliveries of it (ones already queued still go out); naming it again later starts a fresh stream, without the events in between.

## Delivery guarantees

- **At least once.** A consumer may receive the same event more than once (a crash between delivery and recording it). Deduplicate on `event_id`.
- **Not ordered** across claims. Events of one claim are delivered in creation order (`claim.created` before its `claim.canceled` or `claim.completed`).
- **Starting point.** A consumer receives events of a type created after the worker first saw it enabled with that type. It does not get history from before.
- **Retries.** Exponential backoff from 30 seconds, doubling, capped at 6 hours, for up to 20 attempts. After that the delivery is `failed` and stays visible to managers, who can retry it.
- A failed delivery never changes the claim. The claim was completed when the event was written, in the same transaction.

## Event: `claim.completed`, version 1

```json
{
  "event_id": "5b0c2f9e-8d0f-4c56-9d55-6a3a0f0f6b1e",
  "type": "claim.completed",
  "version": 1,
  "occurred_at": "2026-12-01T20:15:00+00:00",
  "claim": {
    "id": 42,
    "member": "alice",
    "media_type": "tv",
    "tmdb_id": 1399,
    "season_number": 1,
    "variant_key": "res=2160p",
    "title": "Game of Thrones",
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": null
  },
  "completion": {
    "mode": "automatic",
    "reason": "Matched Show.S01.2160p.WEB-DL.DV-GRP from Tracker.",
    "actor": null
  },
  "release": {
    "id": 7,
    "name": "Show.S01.2160p.WEB-DL.DV-GRP"
  },
  "sighting": {
    "id": 19,
    "source": "reference",
    "source_item_id": "abc-123",
    "published_at": "2026-12-01T20:00:00+00:00",
    "url": "https://tracker.example/t/abc-123"
  }
}
```

- `event_id` is stable: retries send the same value.
- `occurred_at` is when the claim was completed. Every timestamp is RFC 3339 in UTC (`+00:00`).
- `claim.member` is the claimer's username and `claim.title` the title when the claim was made, both as of completion. `claim.season_number` is `null` for a movie. `claim.variant_key` lists the variant's attributes as `key=value` pairs sorted by key and joined by `|` (`dr=dv|res=2160p`).
- `completion.mode` is `automatic` or `manual`.
  - `automatic`: `actor` is `null`, and `reason` is a sentence for people, `Matched <release name> from <source label>.`, ending `, confirmed by <manager>.` when a manager confirmed a sighting from an untrusted source. Don't parse it; use `release` and `sighting`.
  - `manual`: `actor` is the manager's username and `reason` is their text. `sighting` is the sighting they completed it from, or `null`; `release` is that sighting's release, or `null`.
- `sighting.source` is the source's name (its short ID, as on **Releases → Sources**). `sighting.url` may be `null`.
- `claim.expires_at` is when the claim expires unless renewed, or `null` when it doesn't expire (the group sets no lifetime).
- Within version 1, later core releases may add fields. Ignore fields you don't know.
- Payloads carry no secrets and no credentials.

## Common fields (every event)

`event_id`, `type`, `version`, `occurred_at` (when the change happened) and `claim` (the object above) are in every event. Each type adds the sections below. Nothing else changes between types, so one function can read the `claim` part of any event.

## Event: `claim.created`, version 1 (1.1)

A member claimed a variant. No extra section.

```json
{
  "event_id": "0c7e3d6a-2f4b-4a51-9a60-3f3c1e2b9d10",
  "type": "claim.created",
  "version": 1,
  "occurred_at": "2026-11-20T10:00:00+00:00",
  "claim": {
    "id": 42,
    "member": "alice",
    "media_type": "tv",
    "tmdb_id": 1399,
    "season_number": 1,
    "variant_key": "res=2160p",
    "title": "Game of Thrones",
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": "2026-12-20T10:00:00+00:00"
  }
}
```

## Event: `claim.canceled`, version 1 (1.1)

The member canceled their claim, or a manager released it.

```json
{
  "event_id": "7d1f0b2c-5e8a-4f0e-8c3b-1a2b3c4d5e6f",
  "type": "claim.canceled",
  "version": 1,
  "occurred_at": "2026-11-25T09:30:00+00:00",
  "claim": {
    "id": 42,
    "member": "alice",
    "media_type": "tv",
    "tmdb_id": 1399,
    "season_number": 1,
    "variant_key": "res=2160p",
    "title": "Game of Thrones",
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": "2026-12-20T10:00:00+00:00"
  },
  "cancellation": {
    "actor": "bob",
    "reason": "Duplicate of another claim."
  }
}
```

- `cancellation.actor` is who canceled it: the member (`claim.member`) or a manager. `reason` is their text; a manager must give one, a member may (`null` otherwise).

## Event: `claim.expired`, version 1 (1.1)

The claim passed `claim.expires_at` without being renewed. No extra section; `occurred_at` is when the worker expired it.

```json
{
  "event_id": "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7c6d",
  "type": "claim.expired",
  "version": 1,
  "occurred_at": "2026-12-20T10:00:05+00:00",
  "claim": {
    "id": 42,
    "member": "alice",
    "media_type": "tv",
    "tmdb_id": 1399,
    "season_number": 1,
    "variant_key": "res=2160p",
    "title": "Game of Thrones",
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": "2026-12-20T10:00:00+00:00"
  }
}
```

## Event: `claim.renewed`, version 1 (1.1)

The member renewed the claim (its lifetime restarts), or a manager extended it. `claim.expires_at` is the new deadline.

```json
{
  "event_id": "3e2d1c0b-9a8f-4e7d-8c6b-5a4f3e2d1c0b",
  "type": "claim.renewed",
  "version": 1,
  "occurred_at": "2026-12-18T08:00:00+00:00",
  "claim": {
    "id": 42,
    "member": "alice",
    "media_type": "tv",
    "tmdb_id": 1399,
    "season_number": 1,
    "variant_key": "res=2160p",
    "title": "Game of Thrones",
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": "2027-01-17T08:00:00+00:00"
  },
  "renewal": {
    "mode": "extended",
    "actor": "bob",
    "reason": "Waiting for the disc."
  }
}
```

- `renewal.mode` is `renewed` (the member; `reason` is `null`) or `extended` (a manager, with their reason).
