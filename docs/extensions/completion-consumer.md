# Build a completion consumer

A completion consumer reacts when claims change: a claim completing is the main event (post to a tracker, update a credit sheet), but a consumer can also hear about claims being created, canceled, expired or renewed, about tool releases, forum topics and new tracker requests, and about problems staff should look at. This guide walks through one, using the [reference adapter's consumer](https://github.com/jesterr0/ENC0RE/blob/main/adapters/reference/src/enc0re_reference_adapter/consumer.py) as the worked example. Every rule is normative in the [completion consumer contract](../reference/contracts/completion-event.md); this page is the how-to.

## How delivery works

A consumer is **its own program**, in any language, that runs next to Enc0re and talks to it over HTTP, like a release source. It loops:

1. `GET /api/consumer/v2/events` with its token: up to 100 events that are due, oldest first. Each one is leased to the consumer for 5 minutes.
2. Act on each event.
3. `POST /api/consumer/v2/acks`: which events it delivered and which failed, with a reason.
4. When the list comes back empty, wait (30 seconds is a good start) and ask again.

What Enc0re promises:

- **At least once.** You may receive the same event more than once (an acknowledgement that got lost, a lease that ran out). Deduplicate on `event_id`.
- **Oldest first,** so events of one claim arrive in creation order (`claim.created` before its `claim.canceled` or `claim.completed`), but there is no ordering across claims.
- **Retried on failure.** An event you report as failed comes back after 30 seconds, then twice as long each time, capped at 6 hours, for up to 20 attempts. After that the delivery is `failed` and stays visible to managers, who can retry it under **Releases → Deliveries**. A failed delivery never changes the claim: the claim completed when the event was written, in the same transaction.
- **Nothing lost while you're down.** Events wait while the consumer is stopped or paused, without using attempts.
- **Started fresh.** A consumer receives events of a type written after the type was chosen for it; no history from before.

## Register it

An admin opens **Releases → Deliveries**, adds the consumer with an ID, a name and the event types it should receive, and copies the token it shows once. Give the token to your program as a secret (`ENC0RE_CONSUMER_TOKEN=cc_…`).

The event types: `claim.completed`, `claim.created`, `claim.canceled`, `claim.expired`, `claim.renewed`, `tool.released` (Tools module), `forum.topic_published` (forum), `request.opened` (tracker requests), and the staff-only `ops.error`, `ops.claim_review`, `ops.review_summary` and `ops.points_report`. Each type's payload is documented in the [contract](../reference/contracts/completion-event.md); the module pages ([Tools](../using/modules/tools.md), [Forum](../using/modules/forum.md), [Requests](../using/modules/requests.md)) explain what they mean.

Useful pairings: mark a tracker request as being worked on when a member claims (`claim.created`) and clear the mark when they cancel (`claim.canceled`); announce completions to a chat room (`claim.completed`); keep a credit sheet current (`claim.completed` with `completion.episode_count`); post `ops.error` to a private staff room.

## Write the loop

In Python, with the standard library only:

```python
def poll_once(core) -> None:
    while events := core.get("/api/consumer/v2/events?limit=100")["events"]:
        delivered, failed = [], []
        for event in events:
            try:
                handle(event)
            except Exception as exc:
                failed.append({"event_id": event["event_id"], "error": str(exc)[:500]})
            else:
                delivered.append(event["event_id"])
        core.post("/api/consumer/v2/acks", {"delivered": delivered, "failed": failed})


def handle(event: dict) -> None:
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
- **Acknowledge within the lease** (`lease_seconds`, 300). Acknowledge each page as you finish it rather than all at the end, and set timeouts on what you call.
- **Report failures, don't swallow them.** A failed event comes back later and managers see your `error` text, so make it a short sentence a manager can act on, without secrets.
- **Stop on `401` and `403`.** The token was replaced or the consumer was paused: that won't fix itself, so exit or wait for an operator rather than hammering the core.
- **Ignore fields you don't know.** Later core releases may add some; within version 1 they are additive.
- **Report your own health** if it can fail on its own (a chat webhook, a login): `POST /api/consumer/v2/status`, and send warnings and errors to `POST /api/consumer/v2/logs` so admins see them under **Settings → Logs** ([the contract](../reference/contracts/completion-event.md#post-apiconsumerv2status-and-post-apiconsumerv2logs)).
- **Keep your state in your own storage:** a file on a volume, your own database. Not in Enc0re's tables.

## Event fields worth knowing

Every event carries `event_id`, `type`, `version`, `occurred_at` (RFC 3339, UTC) and the type's payload. For `claim.completed`:

- `claim.member` is the claimer's username, `claim.title` the title as of completion, `claim.variant_key` the variant as sorted `key=value` pairs (`dr=dv|res=2160p`), `claim.expires_at` when the claim expires unless renewed (`null` when it doesn't).
- `completion.mode` is `automatic` or `manual`; for `manual`, `actor` is the manager's username and `reason` their text. Don't parse `reason`: use `release` and `sighting`.
- `completion.episode_count` is the season's episode count in the catalog, for credit sheets and announcements (`null` for movies and unlisted seasons; metadata, not a statement about the release: [decision 0002](../reference/decisions/0002-season-numbering.md)).
- `release` and `sighting` name what completed the claim; either can be `null` (a manual completion may have neither).

## The reference consumer

The [reference consumer](https://github.com/jesterr0/ENC0RE/blob/main/adapters/reference/src/enc0re_reference_adapter/consumer.py) appends each event to a JSON Lines file, skipping event IDs it already wrote, and reports an event it cannot write as failed:

```sh
uv tool install ./adapters/reference
ENC0RE_URL=http://localhost:8417 ENC0RE_CONSUMER_TOKEN=cc_... \
ENC0RE_REFERENCE_EVENTS_FILE=./completions.jsonl \
  enc0re-reference-consumer            # --once for a single pass, --interval 30
```

## Next

- [Test your consumer against the contract](testing.md) with `PollingConsumerChecks` from the adapter test kit.
- [Deploy it](deploying.md) as a service of its own next to Enc0re.
