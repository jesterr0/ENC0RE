# Build a completion consumer

A completion consumer reacts when claims change: a claim completing is the main event (post to a tracker, update a credit sheet), but a consumer can also hear about claims being created, canceled, expired or renewed, and about tool releases, forum topics and new tracker requests. This guide walks through one, using the [reference adapter's consumer](https://github.com/jesterr0/ENC0RE/blob/main/adapters/reference/src/enc0re_reference_adapter/consumer.py) as the worked example. Every rule is normative in the [completion consumer contract](../reference/contracts/completion-event.md); this page is the how-to.

## How delivery works

A consumer runs **inside the worker** — it is not a separate service. The worker calls your `deliver(event)` function for each event:

- **At least once.** You may receive the same event more than once (a crash between delivery and recording it). Deduplicate on `event_id`.
- **Oldest first,** so events of one claim arrive in creation order (`claim.created` before its `claim.canceled` or `claim.completed`), but there is no ordering across claims.
- **Retried on failure.** Exponential backoff from 30 seconds, doubling, capped at 6 hours, for up to 20 attempts. After that the delivery is `failed` and stays visible to managers, who can retry it under **Releases → Deliveries**. A failed delivery never changes the claim — the claim completed when the event was written, in the same transaction.
- **Started fresh.** A consumer receives events of a type created after the worker first saw it enabled with that type; no history from before.

Returning from `deliver` means delivered. Raising means failed; the worker retries later.

## Write `deliver`

Register your function in the extension dict (see [registering](index.md#registering)):

```toml
"capabilities": {"completion_consumer": {"contract": "1.0", "deliver": "my_tracker.consumer:deliver"}}
```

Then switch on the event type:

```python
def deliver(event: dict) -> None:
    if already_done(event["event_id"]):
        return
    if event["type"] == "claim.completed":
        post_to_tracker(event["claim"], event["release"], timeout=10)
    elif event["type"] == "claim.created":
        mark_request_in_progress(event["claim"], timeout=10)
    remember(event["event_id"])
```

The rules:

- **Deduplicate on `event_id`.** Delivery is at least once, and retries send the same `event_id`.
- **Be quick and set timeouts.** The worker delivers between its other jobs, so a consumer that hangs delays matching.
- **Ignore fields you don't know.** Later core releases may add some; within version 1 they are additive.
- **Keep your state in your own storage:** a file, your own database, or your own schema named after your extension (`ext_my_tracker`). Not in Enc0re's tables. In the standard image, the writable place for an extension's files is `/data/ext` on a volume — [deploying](deploying.md) covers it.
- **Payloads carry no secrets.** Don't put credentials in what you send back.

## Choosing events

A consumer receives only the event types it names:

```python
"capabilities": {"completion_consumer": {
    "contract": "1.0",
    "deliver": "my_tracker.consumer:deliver",
    "events": ["claim.completed", "claim.created", "claim.canceled"],
}}
```

- Without `events`, a consumer receives `claim.completed` only.
- The full list: `claim.completed`, `claim.created`, `claim.canceled`, `claim.expired`, `claim.renewed`, `tool.released` (Tools module), `forum.topic_published` (forum) and `request.opened` (tracker requests). Each type's payload is documented in the [contract](../reference/contracts/completion-event.md); the module pages ([Tools](../using/modules/tools.md), [Forum](../using/modules/forum.md), [Requests](../using/modules/requests.md)) explain what they mean.
- An unknown type, an empty list, or a type named twice is refused at startup (`enc0re check`).
- Removing a type stops new deliveries of it (ones already queued still go out); naming it again later starts a fresh stream, without the events in between.

Useful pairings: mark a tracker request as being worked on when a member claims (`claim.created`) and clear the mark when they cancel (`claim.canceled`); announce completions to a chat room (`claim.completed`); keep a credit sheet current (`claim.completed` with `completion.episode_count`).

## Event fields worth knowing

Every event carries `event_id`, `type`, `version`, `occurred_at` (RFC 3339, UTC) and the type's payload. For `claim.completed`:

- `claim.member` is the claimer's username, `claim.title` the title as of completion, `claim.variant_key` the variant as sorted `key=value` pairs (`dr=dv|res=2160p`), `claim.expires_at` when the claim expires unless renewed (`null` when it doesn't).
- `completion.mode` is `automatic` or `manual`; for `manual`, `actor` is the manager's username and `reason` their text. Don't parse `reason` — use `release` and `sighting`.
- `completion.episode_count` is the season's episode count in the catalog, for credit sheets and announcements (`null` for movies and unlisted seasons; metadata, not a statement about the release — [decision 0002](../reference/decisions/0002-season-numbering.md)).
- `release` and `sighting` name what completed the claim; either can be `null` (a manual completion may have neither).

## The reference consumer

The [reference consumer](https://github.com/jesterr0/ENC0RE/blob/main/adapters/reference/src/enc0re_reference_adapter/consumer.py) appends each event to a JSONL file, skipping event IDs it already wrote. Enable it with:

```sh
ENC0RE_EXTENSIONS=reference
ENC0RE_REFERENCE_EVENTS_FILE=/data/ext/completions.jsonl
```

`enc0re extensions` shows it with its capabilities and settings; `enc0re check` fails if it is enabled but missing, incompatible, or its file setting is unset.

## Next

- [Test your consumer against the contracts](testing.md) with `ConsumerChecks` from the adapter test kit.
- [Deploy it](deploying.md) into the core's image — consumers install there, not as separate services.