# Completion consumer contract 1.0 (draft)

Status: **draft**, stabilized in milestone 4. A completion consumer is trusted server software installed next to the core. It reacts to finished claims (posting to a tracker, updating a credit sheet). It never changes claims.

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
    "reason": "matched",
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
- `completion.mode` is `automatic` or `manual`. For `manual`, `actor` is the manager's username, `reason` is their text, and `release` and `sighting` may be `null`.
- Payloads carry no secrets and no credentials.
