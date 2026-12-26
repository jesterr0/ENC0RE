# Completion consumer contract 2.1

Status: **stable**. Changes follow the [compatibility](extensions.md#compatibility) policy. Check a consumer with `PollingConsumerChecks` and `ConsumerChecks` from the [adapter test kit](../../extensions/testing.md).

A completion consumer (an "event consumer") is a program that runs next to the core, on its own, and acts on what happens to claims: completed (posting to a tracker, updating a credit sheet), created, canceled, expired and renewed (marking a tracker request as being worked on, announcing work to a chat room). It can also receive events that aren't about a claim: `tool.released` from the Tools module (announcing a new tool version), `forum.topic_published` from the forum (announcing News) and `request.opened` for a new tracker request (announcing it to chat), and **operator events** meant for the group's staff (errors, sightings waiting for a person, a weekly points report). It never changes claims.

| Version | Change |
| --- | --- |
| 1.0 | First version: a Python function the worker called in process. |
| 1.1 | Operator events for staff: `ops.error`, `ops.claim_review`, `ops.points_report`. |
| 1.2 | `ops.review_summary`: one event when many sightings go to review at once. `ops.claim_review` is sent once per sighting and reason, not on every re-match. |
| 2.0 | A consumer is its own process that asks the core for its events over HTTP with a token, and acknowledges each one. An admin registers it in the app with the event types it wants. The event payloads are unchanged. Core 0.4 and later support 2.x only. |
| 2.1 | `claim.public_label` in every event with a `claim`. |

## Registering

An admin adds the consumer under **Releases → Deliveries**: an ID (lowercase letters, digits and dashes, at most 32 characters; it never changes), a name for people, and the event types it receives. The app shows its token once; **New token** replaces it (the old one stops working at once). An admin can also change its name and event types, pause it, or delete it.

Give the token to the consumer's process, for example as `ENC0RE_CONSUMER_TOKEN`, and keep it in a deployment secret. Consumer tokens start with `cc_`.

### Choosing events

A consumer receives only the event types it is registered for, at least one:

`claim.completed`, `claim.created`, `claim.canceled`, `claim.expired`, `claim.renewed`, `tool.released`, `forum.topic_published`, `request.opened`, and the [operator events](#operator-events) `ops.error`, `ops.claim_review`, `ops.review_summary`, `ops.points_report`.

- A type's stream starts when it is chosen: the consumer receives events of that type written from then on, not earlier ones.
- Removing a type stops new deliveries of it (ones already queued still go out); choosing it again later starts a fresh stream, without the events in between.

## The API

All routes take the consumer's token as `Authorization: Bearer cc_…` and answer JSON. Errors are `{"detail": {"code", "message"}}`:

| Status | Code | When |
| --- | --- | --- |
| 401 | `bad_token` | The token is missing or unknown (also after **New token** or a delete). |
| 403 | `consumer_disabled` | An admin paused the consumer. Its events wait; they go out once it is enabled again. |
| 413 | `body_too_large` | An acknowledgement over 256 KB. |
| 422 | `invalid_query` | `limit` is not a whole number from 1 to 100. |
| 422 | `invalid_ack` | The acknowledgement is not valid. `errors` lists `{field, message}` for every problem (`field` is a dotted path such as `failed.0.error`); a body that is not JSON gets this code with an empty `errors`. |

### `GET /api/consumer/v2/consumer`

Who the token belongs to, also while paused:

```js
{"name": "chat", "label": "Chat room", "enabled": true,
 "events": ["claim.completed", "claim.created"], "contracts": ["2.0"], "lease_seconds": 300}
```

### `GET /api/consumer/v2/events?limit=50`

Up to `limit` (1–100, default 50) events that are due for this consumer, oldest first, each the full event document described below:

```js
{"events": [{"event_id": "5b0c2f9e-…", "type": "claim.completed", "version": 1, "...": "..."}],
 "lease_seconds": 300}
```

Each event handed out is **leased** to the consumer for `lease_seconds`: it is not handed out again in that time. Acknowledge it before the lease runs out; an event whose lease runs out without an answer is handed out again. An empty list means nothing is due now: wait before asking again (the reference consumer waits 30 seconds).

### `POST /api/consumer/v2/acks`

What happened to events it was given, up to 500 in one request:

```js
{"delivered": ["5b0c2f9e-…"],
 "failed": [{"event_id": "0c7e3d6a-…", "error": "The tracker answered 503."}]}
```

Answer: `{"delivered": 1, "failed": 1, "ignored": []}`.

- `delivered`: the consumer has acted on the event. It is not handed out again. An event that had already failed for good is accepted too: the consumer did deliver it.
- `failed`: it could not. `error` is a short sentence for managers (at most 500 characters are kept), shown on **Releases → Deliveries**; don't put secrets in it. The event is handed out again after a delay.
- `ignored` lists event ids that are not waiting for this consumer (unknown, already delivered, or a failure for an event no longer pending). It is not an error, so sending an acknowledgement twice is safe.
- Either list may be left out.

### `POST /api/consumer/v2/status` and `POST /api/consumer/v2/logs`

The consumer's own health and its warnings and errors, with the same bodies, limits and answers as a release source's [status reports](release-source.md#status-reports) and [log reports](release-source.md#log-reports). They are shown under the consumer's label on **Settings → Overview** and under its ID on **Settings → Logs**. A status body is at most 64 KB (`413` `body_too_large`). A paused consumer's reports are stored but not shown; a deleted consumer's go with it.

```js
{"key": "webhook", "label": "Chat webhook", "state": "degraded", "detail": "Answered 502 twice", "ttl_seconds": 300}
```

## Delivery guarantees

- **At least once.** A consumer may receive the same event more than once (a lease that ran out, an acknowledgement that was lost). Deduplicate on `event_id`.
- **Oldest first, not ordered** across claims. Events are handed out by when they were written, so events of one claim go out in creation order (`claim.created` before its `claim.canceled` or `claim.completed`) unless one of them failed and waits for a retry.
- **Starting point.** A consumer receives events of a type written after the type was chosen for it. It does not get history from before.
- **Retries.** Each hand-out is an attempt. After a failure the event waits 30 seconds, then twice as long after each further failure, capped at 6 hours. After 20 attempts (failed, or leased and never answered) the delivery is `failed` and stays visible to managers, who can retry it. A consumer that is offline uses no attempts: its events wait.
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
    "year": 2011,
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": null,
    "public_label": null
  },
  "completion": {
    "mode": "automatic",
    "reason": "Matched Show.S01.2160p.WEB-DL.DV-GRP from Tracker.",
    "actor": null,
    "episode_count": 10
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
- `claim.member` is the claimer's username and `claim.title` the title when the claim was made, both as of completion. `claim.year` is the title's year in the catalog when the event was written (a movie's release year, a series' first air year, not the season's), or `null` when the catalog has no date. `claim.season_number` is `null` for a movie. `claim.variant_key` lists the variant's attributes as `key=value` pairs sorted by key and joined by `|` (`dr=dv|res=2160p`).
- `completion.mode` is `automatic` or `manual`.
  - `automatic`: `actor` is `null`, and `reason` is a sentence for people, `Matched <release name> from <source label>.`, ending `, confirmed by <manager>.` when a manager confirmed a sighting from an untrusted source. Don't parse it; use `release` and `sighting`.
  - `manual`: `actor` is the manager's username and `reason` is their text. `sighting` is the sighting they completed it from, or `null`; `release` is that sighting's release, or `null`.
- `completion.episode_count` is the season's episode count in the catalog (TMDB) when the claim completed, for credit sheets and announcements. It is `null` for a movie and for a season the catalog doesn't list or lists without a count. It is metadata, not a statement about the release: a season number is the release's own numbering (decision 0002), so a release may hold a different number of episodes.
- `sighting.source` is the source's name (its short ID, as on **Releases → Sources**). `sighting.url` may be `null`.
- `claim.expires_at` is when the claim expires unless renewed, or `null` when it doesn't expire (the group sets no lifetime).
- `claim.public_label` (2.1) is free text the member put on the claim for others to read, such as `REPACK`: up to 40 characters, or `null`. It is the label when the event was written; changing it later sends no event. Escape it like any text people type.
- Within version 1, later core releases may add fields. Ignore fields you don't know.
- Payloads carry no secrets and no credentials.

## Common fields (every event)

`event_id`, `type`, `version` and `occurred_at` (when the change happened) are in every event. Every `claim.*` event also has `claim` (the object above); each type adds the sections below. Nothing else changes between claim types, so one function can read the `claim` part of any of them. Events that aren't about a claim (`tool.*`, `forum.*`, `request.*`) have no `claim` section: check `type` before reading it.

## Event: `claim.created`, version 1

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
    "year": 2011,
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": "2026-12-20T10:00:00+00:00",
    "public_label": null
  }
}
```

## Event: `claim.canceled`, version 1

The member canceled their claim, or a manager released it. Deleting an active claim (decision 0005) also sends this event, with `cancellation.reason` "Claim deleted."; the claim's id then no longer resolves.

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
    "year": 2011,
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": "2026-12-20T10:00:00+00:00",
    "public_label": null
  },
  "cancellation": {
    "actor": "bob",
    "reason": "Duplicate of another claim."
  }
}
```

- `cancellation.actor` is who canceled it: the member (`claim.member`) or a manager. `reason` is their text; a manager must give one, a member may (`null` otherwise).

## Event: `claim.expired`, version 1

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
    "year": 2011,
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": "2026-12-20T10:00:00+00:00",
    "public_label": null
  }
}
```

## Event: `claim.renewed`, version 1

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
    "year": 2011,
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": "2027-01-17T08:00:00+00:00",
    "public_label": null
  },
  "renewal": {
    "mode": "extended",
    "actor": "bob",
    "reason": "Waiting for the disc."
  }
}
```

- `renewal.mode` is `renewed` (the member; `reason` is `null`) or `extended` (a manager, with their reason).

## Event: `tool.released`, version 1

A manager published a new release of a tool ([Tools module](../../using/modules/tools.md)). Sent once per release, in the same transaction. Editing or deleting a release sends nothing. There is no `claim` section.

```json
{
  "event_id": "5b6c7d8e-1f2a-4b3c-9d8e-7f6a5b4c3d2e",
  "type": "tool.released",
  "version": 1,
  "occurred_at": "2026-12-01T20:15:00+00:00",
  "tool": {
    "id": 3,
    "name": "Encode helper",
    "download_url": "https://example.org/encode-helper",
    "path": "/tools#tool-3"
  },
  "release": {
    "id": 12,
    "version": "2.4.0",
    "important": true,
    "announce": true,
    "changelog": "- Faster scene detection.",
    "author": "bob",
    "created_at": "2026-12-01T20:15:00+00:00"
  }
}
```

- `tool.path` is relative to the site: the core has no public URL setting, so an announcer adds its own base URL.
- `tool.download_url` may be `null`.
- `release.announce` is the manager's "Announce" checkbox. An announcer skips releases with `false` (a quiet fix); other consumers may still act on them.
- `release.changelog` is the Markdown source, as the manager wrote it.
- `release.author` is the manager's username, or `null` if the account is gone.

## Event: `forum.topic_published`, version 1

A topic became visible in the forum: posted straight away, or a draft published. Sent once per topic, in the same transaction, for every category. Replies, edits, moves, pins, locks and removals send nothing. There is no `claim` section.

```json
{
  "event_id": "8d9e0f1a-2b3c-4d5e-8f6a-7b8c9d0e1f2a",
  "type": "forum.topic_published",
  "version": 1,
  "occurred_at": "2026-12-01T20:15:00+00:00",
  "category": {
    "id": 2,
    "name": "News",
    "slug": "news",
    "visibility": "members",
    "news": true,
    "announce": true
  },
  "topic": {
    "id": 31,
    "title": "New encoding guidelines",
    "path": "/forum/news/31",
    "author": "bob",
    "body": "The **new** guidelines apply from Monday.",
    "published_at": "2026-12-01T20:15:00+00:00"
  }
}
```

- `category.announce` is the category's "Announce" setting (Settings → Forum). An announcer skips topics with `false`; other consumers may still act on them.
- `category.visibility` is `members`, or `moderators` for a staff room that members can't see. An announcer that posts to a members' channel must skip `moderators`, even with `announce` on.
- `category.news` is true for a category whose newest topics show on the home page.
- `topic.path` is relative to the site, as `tool.path` is: an announcer adds its own base URL.
- `topic.body` is the first post's Markdown source as it was when published. Later edits send nothing.
- `topic.author` is the author's username, or `null` if the account is gone. For a draft, it is the author, not the moderator who published it.
- The category's name and slug are the ones at publishing time. A topic moved later keeps the event it had.

## Event: `request.opened`, version 1

A tracker request is open: first seen open on a release source ([Requests module](../../using/modules/requests.md)), or reopened after the tracker had it pending or filled. Sent once per opening, in the worker's transaction, after the request was matched, so the event can name the title. Updates (a raised reward, a new description), fills and withdrawals send nothing. There is no `claim` section.

```json
{
  "event_id": "9e0f1a2b-3c4d-4e5f-9a6b-8c9d0e1f2a3b",
  "type": "request.opened",
  "version": 1,
  "occurred_at": "2026-12-01T20:15:00+00:00",
  "request": {
    "id": 8,
    "source": { "name": "tracker", "label": "Tracker" },
    "name": "Some Movie 2010 2160p",
    "url": "https://tracker.example/requests/8812",
    "requested_at": "2026-12-01T20:00:00+00:00",
    "claimed_on_tracker": false,
    "reward": { "amount": 125000.0, "unit": "BON" }
  },
  "work": {
    "media_type": "movie",
    "tmdb_id": 550,
    "title": "Some Movie",
    "season_number": null,
    "episode_number": null,
    "variant_key": "res=2160p",
    "variant_label": "2160p",
    "path": "/title/movie/550"
  }
}
```

- `work` is `null` when the matcher couldn't place the request (no title in the catalog, conflicting IDs, several seasons); a manager may set the title later, which sends nothing more. Post `request.name` and `request.url` then.
- `work.variant_key` and `variant_label` are `null` when the request names no variant (it asks for the title or season as a whole). `episode_number` is set for an episode request, which counts for its season.
- `work.path` is relative to the site, as `tool.path` is: an announcer adds its own base URL.
- `request.url`, `claimed_on_tracker` and `reward` may be `null`. `reward.amount` is a JSON number.
- Not sent for a request already filled (a release of the group was found before the worker got to it), or for one first seen more than 3 days after `requested_at` (a tracker's first sweep of its request list would otherwise flood a chat). Those are skipped for good.

## Operator events

Operator events are for the group's staff, never members: send them to a staff chat room, a mailbox or a ticket queue. They have no `claim` section unless the table says so. Nothing is written when no consumer is registered for the type.

### Event: `ops.error`, version 1

A worker task started failing. Sent once when a task goes from succeeding to failing, and again only after it has succeeded in between, so a task that keeps failing does not repeat. The same text a manager sees on **Settings → Jobs** is `error.message`.

```json
{
  "event_id": "0c1d2e3f-4a5b-4c6d-8e7f-9a0b1c2d3e4f",
  "type": "ops.error",
  "version": 1,
  "occurred_at": "2026-12-01T20:15:00+00:00",
  "error": {
    "origin": "worker",
    "task": "release-matching",
    "label": "Match release sightings",
    "message": "RuntimeError. See the worker log for details.",
    "traceback": "Traceback (most recent call last): ..."
  }
}
```

- `traceback` is the last 4,000 characters, or `null`. It can contain internal paths and values: send this event only to a private staff channel.
- `message` alone is the safe summary the Jobs page shows.

### Event: `ops.claim_review`, version 1

A release sighting could not be matched on its own and waits in the review queue (a conflicting title, several seasons, a release inside the tolerance window, a closed claim). A review-mode source sends every sighting to review by design (`untrusted_source`); those are not reported.

The worker sends review alerts once release matching has caught up, at most once per sighting and reason: a re-match that leaves a sighting in review for the same reason (a settings or profile change, `enc0re reparse`) sends nothing. When more than 5 sightings are new to review at once, they go out as one [`ops.review_summary`](#event-opsreview_summary-version-1) instead, and no `ops.claim_review` is sent for them. A consumer that names only `ops.claim_review` hears nothing about such a burst; the sightings are still in the review queue.

```json
{
  "event_id": "1d2e3f4a-5b6c-4d7e-9f80-0a1b2c3d4e5f",
  "type": "ops.claim_review",
  "version": 1,
  "occurred_at": "2026-12-01T20:15:00+00:00",
  "review": { "reason": "tolerance_window", "detail": null },
  "sighting": { "id": 19, "source": "tracker", "source_label": "Tracker", "name": "Show.S01.2160p.WEB-DL.DV-GRP" },
  "claim": { "id": 42, "member": "alice", "media_type": "tv", "tmdb_id": 1399, "season_number": 1, "variant_key": "res=2160p", "title": "Show", "year": 2011, "created_at": "2026-11-20T10:00:00+00:00", "expires_at": null, "public_label": null }
}
```

- `review.reason` is the matcher's reason code (as on the Review page); `detail` is a sentence or `null`.
- `claim` is present only when the matcher found the claim the sighting is about. It has the shape of the `claim` section of every claim event.

### Event: `ops.review_summary`, version 1

More than 5 sightings went to review at once: a profile or settings change matched the queue again, a source caught up on a backlog. One event for the lot, in place of an `ops.claim_review` for each.

```json
{
  "event_id": "3f4a5b6c-7d8e-4f90-b1a2-2c3d4e5f6071",
  "type": "ops.review_summary",
  "version": 1,
  "occurred_at": "2026-12-16T19:35:24+00:00",
  "summary": {
    "new": 2485,
    "in_review": 2555,
    "reasons": { "no_group": 2480, "unknown_title": 5 },
    "sources": { "beyondhd": 2485 },
    "examples": [
      { "id": 19, "name": "Show.S01.2160p.WEB-DL.DV", "reason": "no_group" }
    ]
  }
}
```

- `new` is how many sightings this event is about; `in_review` is the whole queue now.
- `reasons` (matcher reason codes, as on the Review page) and `sources` (source names) count the new ones, largest first.
- `examples` are up to 5 of them, oldest first. Link staff to the Review page, where they can filter by reason and act on all of them at once.

### Event: `ops.points_report`, version 1

The weekly [contribution](../../using/modules/contribution.md) report. An admin turns it on and picks the day and hour (UTC) under **Contribution settings**. It is sent once after each scheduled slot, only while the Contribution module is on. Enabling or changing the schedule starts the clock: no report is sent for a slot already gone.

```json
{
  "event_id": "2e3f4a5b-6c7d-4e8f-a091-1b2c3d4e5f60",
  "type": "ops.points_report",
  "version": 1,
  "occurred_at": "2026-12-07T09:00:04+00:00",
  "report": {
    "generated_at": "2026-12-07T09:00:04+00:00",
    "window_days": 42,
    "minimum": 10.0,
    "counts": { "on_track": 12, "at_risk": 2, "below": 1 },
    "members": [
      { "member": "alice", "status": "at_risk", "active": 11.0, "all_time": 80.0, "falling": 3.0,
        "minimum": 10.0, "exempt": false, "last_completion": "2026-11-20T10:00:00+00:00", "needs_value": 0 }
    ]
  }
}
```

- `status` is `on_track`, `at_risk`, `below` or `new`. `minimum` is the member's own (a label's override, else the site-wide one) and may be `null`. Deactivated members are left out. Members are in name order.
