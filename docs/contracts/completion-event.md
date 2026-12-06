# Completion consumer contract 1.6

Status: **stable**. Changes follow the [compatibility](extensions.md#compatibility) and [deprecation](extensions.md#deprecation-policy) policy. Check a consumer with `ConsumerChecks` from the test kit in `adapters/testkit`.

A completion consumer (an "event consumer" since 1.1) is trusted server software installed next to the core. It reacts to what happens to claims: completed (posting to a tracker, updating a credit sheet) and, since 1.1, created, canceled, expired and renewed (marking a tracker request as being worked on, announcing work to a chat room). Since 1.2 it can also receive events that aren't about a claim: `tool.released` from the Tools module (announcing a new tool version), since 1.4 `forum.topic_published` from the forum (announcing News) and, since 1.5, `request.opened` for a new tracker request (announcing it to chat). It never changes claims.

| Version | Change |
| --- | --- |
| 1.6 | `claim.year` on every claim event. |
| 1.5 | New event type `request.opened`. |
| 1.4 | New event type `forum.topic_published`. |
| 1.3 | `completion.episode_count` on `claim.completed`. |
| 1.2 | Events that aren't about a claim, which carry no `claim` section. New event type `tool.released`. |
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
- Naming a type needs at least the contract version that added it: `"contract": "1.1"` for the 1.1 types, `"1.2"` for `tool.released`, `"1.4"` for `forum.topic_published`, `"1.5"` for `request.opened`. An unknown type, an empty list, or a type named twice is refused at startup (`enc0re check`).
- A consumer's stream of each type starts when the worker first sees it named. Removing a type stops new deliveries of it (ones already queued still go out); naming it again later starts a fresh stream, without the events in between.

## Delivery guarantees

- **At least once.** A consumer may receive the same event more than once (a crash between delivery and recording it). Deduplicate on `event_id`.
- **Not ordered** across claims. Events are handed out oldest first, so events of one claim are delivered in creation order (`claim.created` before its `claim.canceled` or `claim.completed`).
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
    "year": 2011,
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": null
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
- `claim.member` is the claimer's username and `claim.title` the title when the claim was made, both as of completion. `claim.year` (1.6) is the title's year in the catalog when the event was written (a movie's release year, a series' first air year, not the season's), or `null` when the catalog has no date. `claim.season_number` is `null` for a movie. `claim.variant_key` lists the variant's attributes as `key=value` pairs sorted by key and joined by `|` (`dr=dv|res=2160p`).
- `completion.mode` is `automatic` or `manual`.
  - `automatic`: `actor` is `null`, and `reason` is a sentence for people, `Matched <release name> from <source label>.`, ending `, confirmed by <manager>.` when a manager confirmed a sighting from an untrusted source. Don't parse it; use `release` and `sighting`.
  - `manual`: `actor` is the manager's username and `reason` is their text. `sighting` is the sighting they completed it from, or `null`; `release` is that sighting's release, or `null`.
- `completion.episode_count` (1.3) is the season's episode count in the catalog (TMDB) when the claim completed, for credit sheets and announcements. It is `null` for a movie and for a season the catalog doesn't list or lists without a count. It is metadata, not a statement about the release: a season number is the release's own numbering (decision 0002), so a release may hold a different number of episodes.
- `sighting.source` is the source's name (its short ID, as on **Releases → Sources**). `sighting.url` may be `null`.
- `claim.expires_at` is when the claim expires unless renewed, or `null` when it doesn't expire (the group sets no lifetime).
- Within version 1, later core releases may add fields. Ignore fields you don't know.
- Payloads carry no secrets and no credentials.

## Common fields (every event)

`event_id`, `type`, `version` and `occurred_at` (when the change happened) are in every event. Every `claim.*` event also has `claim` (the object above); each type adds the sections below. Nothing else changes between claim types, so one function can read the `claim` part of any of them. Events that aren't about a claim (1.2: `tool.*`) have no `claim` section: check `type` before reading it.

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
    "year": 2011,
    "created_at": "2026-11-20T10:00:00+00:00",
    "expires_at": "2026-12-20T10:00:00+00:00"
  }
}
```

## Event: `claim.canceled`, version 1 (1.1)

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
    "year": 2011,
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
    "year": 2011,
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

## Event: `tool.released`, version 1 (1.2)

A manager published a new release of a tool (Tools module, `docs/scope/tools.md`). Sent once per release, in the same transaction. Editing or deleting a release sends nothing. There is no `claim` section.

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

## Event: `forum.topic_published`, version 1 (1.4)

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

## Event: `request.opened`, version 1 (1.5)

A tracker request is open: first seen open on a release source (docs/scope/request-sources.md), or reopened after the tracker had it pending or filled. Sent once per opening, in the worker's transaction, after the request was matched, so the event can name the title. Updates (a raised reward, a new description), fills and withdrawals send nothing. There is no `claim` section.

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
