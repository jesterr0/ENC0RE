# Completion consumer contract 1.0

Status: **stable**. Changes follow the [compatibility](extensions.md#compatibility) and [deprecation](extensions.md#deprecation-policy) policy. Check a consumer with `ConsumerChecks` from the test kit in `adapters/testkit`.

A completion consumer is trusted server software installed next to the core. It reacts to finished claims (posting to a tracker, updating a credit sheet). It never changes claims.

## Registration

A consumer is an extension with the `completion_consumer` capability, registered through the `enc0re.extensions` entry point (`extensions.md`), which names its `deliver` function:

```python
"capabilities": {"completion_consumer": {"contract": "1.0", "deliver": "my_package.consumer:deliver"}}
```

The operator enables it explicitly by extension ID, `ENC0RE_EXTENSIONS=my-consumer,other`. Installed but unlisted extensions are not loaded. The consumer's name is its extension ID. An enabled consumer that is not installed, is incompatible or lacks a required setting is not loaded; `enc0re check` fails, and managers see it as failing on **Releases → Deliveries**.

The callable signature is `deliver(event: dict) -> None`. Returning means delivered. Raising means failed; the worker retries later.

## Delivery guarantees

- **At least once.** A consumer may receive the same event more than once (a crash between delivery and recording it). Deduplicate on `event_id`.
- **Not ordered** across claims. Events of one claim are delivered in creation order.
- **Starting point.** A consumer receives events created after it was first seen by the worker. It does not get history from before it was enabled.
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
    "created_at": "2026-11-20T10:00:00+00:00"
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
- Within version 1, later core releases may add fields. Ignore fields you don't know.
- Payloads carry no secrets and no credentials.
