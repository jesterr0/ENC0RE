# Release source contract 1.0

Status: **stable**. Changes follow the [compatibility](extensions.md#compatibility) and [deprecation](extensions.md#deprecation-policy) policy: a minor version only adds, and an old major stays supported for at least 12 months. Check an adapter against it with the [adapter test kit](../../extensions/testing.md) (see "Testing an adapter" below).

A release source is a separately installed adapter that reads a tracker and tells the core which releases it saw (and which releases the tracker's users requested). The core decides what a sighting means (matching), never the adapter. An adapter needs no core tables, no ORM models, and no code in this repository.

## Versioning

- Every request body carries `"contract": "1.0"`. The core accepts exactly the versions it lists in `contracts` (from `GET /api/ingest/v1/source`, or `GET /api/version`). Any other value gets `422` with code `unsupported_contract` and `supported`, the list of versions it accepts.
- Within a major version the core only adds optional fields, and a newer core keeps accepting the older minor versions of that major. Adapters must ignore response fields they don't know. The core ignores request fields it doesn't know.
- An adapter written for a newer minor can still talk to an older core: read `contracts`, and send the highest version both know. Fields that version lacks are ignored by that core.
- The response to a batch carries the batch's own `contract` version.

| Version | Core | Change |
| --- | --- | --- |
| 1.0 | 0.1.0 | First version. |

## Transport

Adapters talk to the core over HTTP, from anywhere:

- `POST /api/ingest/v1/sightings`: submit a batch.
- `GET /api/ingest/v1/source`: who am I, is the token valid, what is my checkpoint. Answers `{"name", "label", "mode", "trusted", "enabled", "checkpoint", "contracts"}`; a disabled source still gets `200` here, with `"enabled": false`.
- `POST /api/ingest/v1/withdrawals` and `GET /api/ingest/v1/items`: see "Withdrawing items".
- `POST /api/ingest/v1/requests`, `POST /api/ingest/v1/request-withdrawals` and `GET /api/ingest/v1/request-items`: see "Requests".
- Auth: `Authorization: Bearer <token>`. A manager creates the source and is shown the token once. The core stores only its SHA-256. Rotating it invalidates the old token immediately. These endpoints use no cookie, so they need no CSRF header.

Until core 0.4 the Python core also offered the same calls in process (`enc0re.ingest.submit` and friends); the Rust core has HTTP only.

## Batch

```json
{
  "contract": "1.0",
  "checkpoint": "opaque string, optional, max 1024 chars",
  "sightings": [ { ...sighting... } ]
}
```

- 1 to 500 sightings, each `source_item_id` at most once per batch. A batch is all-or-nothing: if one sighting is invalid, nothing is stored, the checkpoint does not move, and the response lists every problem.
- `checkpoint` is stored in the same transaction as the sightings. An adapter that polls should send its next cursor here and read it back from `GET /source` after a restart. The core never interprets it. Sending no checkpoint (or `null`) leaves the stored one unchanged.
- Types are checked strictly: a number must be a JSON integer (not `"5"`, `5.0` or `true`), and a timestamp must be a string.

### Sighting

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `source_item_id` | string, 1 to 255 chars | yes | The tracker's own ID for this item (torrent ID, post ID). Unique per source. |
| `raw_name` | string, 1 to 512 chars, not blank | yes | The release name exactly as the tracker shows it (leading and trailing spaces are trimmed). Kept forever so the parser can re-read it. |
| `published_at` | RFC 3339 string **with offset** | yes | When the tracker says the release was published, e.g. `2026-12-01T20:00:00Z` or `…+02:00`. A timestamp without an offset, or a Unix number, is rejected. |
| `url` | string, max 2048 chars | no | Link to the item on the tracker, shown to managers. `http` or `https` only. |
| `external_ids` | object | no | See below. Without any usable ID the sighting can't be matched and goes to review. |
| `evidence` | object | no | Structured facts the adapter knows better than the parser. See below. |

`external_ids`:

| Field | Type | Meaning |
| --- | --- | --- |
| `tmdb` | `{"media_type": "movie" \| "tv", "id": int > 0}` | TMDb identity. TMDb IDs are only unique per media type, so both are required. |
| `imdb` | string `tt` + 1 to 10 digits | Resolved through the catalog's IMDb IDs. |
| `tvdb` | int > 0 | Stored. Not used for matching in 1.0 (the catalog has no TVDB IDs). |

Each of them may also be `null` or left out. `external_ids` itself may be left out, but not `null`; the same goes for `evidence`.

`evidence` (every field optional; a field the adapter sends wins over the parser's value for that field only):

| Field | Type | Meaning |
| --- | --- | --- |
| `group` | string, 1 to 64 chars | Release group tag, compared case-insensitively. |
| `scope` | `movie` \| `season` \| `episode` \| `multi_season` | What the release covers. |
| `season` | int, 0 to 9999 | Season number for `season` and `episode`: the release's own numbering, as in its name or the tracker's season field. It may differ from TMDB's (a show TMDB lists as one season can be released as S01 and S02); the core matches it against claims as is and records releases for seasons TMDB doesn't list. |
| `episode` | int, 0 to 99999 | Episode number for `episode`. |
| `resolution` | slug or list | Fills profile attribute `res`. |
| `dynamic_range` | slug or list | Fills profile attribute `dr`. |
| `cut` | slug or list | Fills profile attribute or qualifier `cut`. |
| `extra` | slug or list | Fills profile qualifier `extra`. |
| `attributes` | object, at most 16 entries, `{slug: slug \| list}` | Any other profile attribute, by the profile's attribute key. |

A list (1 to 8 slugs) means "one of these, I don't know which". Values related by the profile's layers are the exception: from core 0.7, `["dv", "hdr10"]` reads as Dolby Vision, the value that carries the other (see **Variant** below), so send one value when you know it. A slug uses the same form as variant profiles: `[a-z0-9][a-z0-9-]*`, at most 32 chars. The core trims and lower-cases slugs before checking them, so `"2160P"` is stored as `2160p`. Well-known values the default parser emits:

| Attribute | Values |
| --- | --- |
| `res` | `480p`, `576p`, `720p`, `1080p`, `2160p`, `4320p` |
| `dr` | `hdr`, `hdr10plus`, `dv`, `hlg` (the parser never infers `sdr`; set a profile default instead) |
| `cut` | with a `cut` qualifier: that qualifier's values, from their labels and aliases (the preset list: `theatrical`, `extended`, `directors`, `directors-definitive`, `alternative`, `unrated`, `uncut`, `uncensored`, `ultimate`, `special`, `collectors`, `deluxe`, `limited`, `criterion`, `festival`, `fan`). Without one, the built-in `theatrical`, `extended`, `directors`, `unrated`, `uncut`, `imax` |
| `extra` | the profile's `extra` qualifier values (preset: `imax`, `open-matte`, `remastered`, `restored`) |
| `source` | `remux`, `bluray`, `webdl`, `webrip`, `hdtv`, `dvd` |

A variant profile that wants automatic matching should use these attribute keys. An attribute the evidence doesn't mention takes the profile attribute's `default`. Without a default the sighting goes to review.

Qualifiers (decision 0003) work differently: a qualifier the evidence doesn't mention means "none", so the release is the plain variant. Qualifiers must match a claim exactly (a Director's Cut release never completes a plain claim, nor the reverse). Two values of one qualifier go to review (`ambiguous_variant`); a value the profile doesn't list fits nothing (`variant_not_claimable`).

How the default parser reads a name (parser version 4):

- **Title first.** Once the matcher knows the title, the catalog's title and original title are skipped at the start of the name, so a title's words are never tags: "South Park: Bigger, Longer & Uncut" names no cut, and "Hunting Season" no season. A name that doesn't start with the title is read whole. A cut or extra before the year still counts ("Movie Unrated 2025").
- **Rating words.** `Unrated`, `Uncut` and `Uncensored` give way to another value of the same qualifier or built-in cut: "Unrated Director's Cut" is `directors`, "Unrated Extended" is `extended`. Alone they are the value. A profile value spelled with the whole phrase wins, as the longest spelling. Two named cuts ("Extended Director's Cut") still go to review.
- **Resolution.** A pixel height (`1080p`) beats the loose markers `4K`, `8K` and `UHD` ("1080p UHD BluRay" is `1080p`). `4K`/`8K` followed by `Remaster(ed)`, `Restored`, `Restoration` or `Scan` is never a resolution.
- **Season.** "Season" followed by a year (`19xx`, `20xx`) is not a season marker; `S2023` still is.

An adapter's own evidence still wins field by field. After a parser change, `enc0re reparse` matches stored sightings again.

## Response

`200`:

```json
{
  "contract": "1.0",
  "accepted": 3,
  "created": 2,
  "updated": 1,
  "unchanged": 0,
  "checkpoint": "the stored checkpoint"
}
```

Errors use the core's usual shape, `{"detail": {"code": "...", "message": "..."}}`:

| Status | Code | When |
| --- | --- | --- |
| 401 | `bad_token` | Missing or unknown token. |
| 403 | `source_disabled` | A manager disabled the source. Retry later; nothing was stored. |
| 413 | `batch_too_large` | Body over 2 MB (2,097,152 bytes). |
| 422 | `unsupported_contract` | See Versioning. `supported` lists the accepted versions. |
| 422 | `invalid_batch` | `errors` lists `{index, field, message}` for every problem. `index` is the sighting's position in the batch, or `null` for a batch-level field (`sightings`, `checkpoint`). `field` is a dotted path such as `external_ids.tmdb.id`; `message` is for people and may change. A body that is not JSON gets this code with an empty `errors`. |

The core checks in this order: token (401), body size and JSON (413, 422), disabled source (403), contract version (422), then the batch.

Any `5xx` or network error: nothing is guaranteed stored. Resend the same batch; replays are safe.

## Replay and updates

- Sending the same `(source, source_item_id)` again with identical content changes nothing (`unchanged`).
- Sending it with different content (a renamed release, a corrected external ID) updates the stored sighting (`updated`). If that sighting has not completed a claim, it is matched again. A completion is never undone by a later update; a manager sees the change in review.
- Several sources may report the same release. Each keeps its own sighting.
- Sending a withdrawn item again (same `source_item_id`) restores it, even with identical content: it is `updated` and matched again.

## Withdrawing items

When the tracker deletes an item (a pulled encode, a removed duplicate), the adapter withdraws it, so the claims site mirrors the tracker. The core keeps the sighting, marked withdrawn, for history.

**What it changes.** A release counts (Browse, Suggestions, the claim form's existing-release check, the releases list, the read API, stats) only while at least one of its sightings is live. When its last live sighting is withdrawn it stops counting; the row is kept, so a later sighting of the same name joins it again. A claim the release completed stays completed and gets a history entry ("release withdrawn"); a completion is never undone. A withdrawn sighting that was waiting for matching or for review leaves the queue (reason `withdrawn`) and is never matched until the source sends it again.

**Listing.** `GET /api/ingest/v1/items?cursor=&limit=` answers `{"contract": "1.0", "source_item_ids": [...], "next_cursor": "..." | null}`: the source's live IDs in a stable order, at most `limit` (default and maximum 5,000) a page. Pass `next_cursor` back as `cursor` until it is `null`. The cursor is opaque; an invalid one gets `422` `invalid_cursor`. A disabled source may still list.

**Withdrawing.** `POST /api/ingest/v1/withdrawals`:

```json
{"contract": "1.0", "source_item_ids": ["123", "456"], "force": false}
```

- 1 to 500 IDs (strings, 1 to 255 chars). An ID listed twice counts once. `force` is optional, `true` or `false`.
- `200`: `{"contract", "withdrawn", "unknown", "already_withdrawn"}`. Unknown and already-withdrawn IDs are counted, not errors, so a replay is safe.
- Same auth, body limit and error shapes as batches. A disabled source gets `403` `source_disabled`.
- `409` `mass_withdrawal` (with `live` and `requested`): the call would withdraw 30% or more of the source's live items. Nothing is withdrawn. Resend with `"force": true` if that is really what happened on the tracker.

**When to withdraw.** The core can't tell a deleted torrent from an incomplete crawl; the adapter decides. Withdraw only after a full sweep that reached the end of the tracker's listing: diff the sweep's IDs against `GET /items` and withdraw what the sweep didn't see. Skip the whole sweep (withdraw nothing) when it found 30% or more fewer items than the source's live count; that is usually a tracker outage or a changed page layout, not deletions. The core's `409` is a backstop for the same mistake.

## Requests

Trackers let their users request a release, often with a reward in the tracker's bonus currency, and some let a request be aimed at one internal group. The adapter sends the requests that are the group's (for example, a tracker filter on the internal group); the core matches each to a title, season and variant and shows it to members (a Requests page, a "Requested" badge in Browse and Suggestions, the title page). Requests never create, change or complete a claim. Any source's token can send them; a source can send only requests, only sightings, or both.

`POST /api/ingest/v1/requests`:

```json
{
  "contract": "1.0",
  "requests": [
    {
      "source_item_id": "8812",
      "name": "Some Movie 2010 2160p",
      "requested_at": "2026-12-01T20:00:00Z",
      "url": "https://tracker.example/requests/8812",
      "status": "open",
      "claimed_on_tracker": false,
      "reward": {"amount": 125000, "unit": "BON"},
      "external_ids": {"tmdb": {"media_type": "movie", "id": 550}},
      "evidence": {"resolution": "2160p"}
    }
  ]
}
```

| Field | Required | Rules |
| --- | --- | --- |
| `source_item_id` | yes | The tracker's request ID, 1 to 255 characters; unique per source. |
| `name` | yes | The request title as the tracker shows it, non-blank, at most 512 characters. The default parser reads the scope, season and variant from it, as from a release name. |
| `requested_at` | yes | RFC 3339 with an offset. |
| `url` | no | `http` or `https`, at most 2048 characters. |
| `status` | no | `open` (default), `pending` (a fill is waiting for the tracker's approval) or `filled`, as the tracker says. |
| `claimed_on_tracker` | no | `true` when someone claimed the request on the tracker. |
| `reward` | no | `{"amount": <number from 0, below 10^17>, "unit": "<1 to 16 characters>"}`. The amount is stored to 2 decimals. Send a JSON number; normalise a tracker's `"1,000.00"` first. |
| `external_ids`, `evidence` | no | As for a sighting. `evidence.group` is ignored: requests have no release group. |

Nothing about the requester (name, description) is part of the contract.

- **Batches:** 1 to 500 requests, all-or-nothing validation, the same body limit, auth and error shapes as sighting batches; a repeated `source_item_id` in one batch is an error. A disabled source gets `403`. A request batch leaves the source's checkpoint alone.
- **Response:** `{"contract", "accepted", "created", "updated", "unchanged"}`.
- **Replay and updates:** keyed by `(source, source_item_id)`. The same content again is `unchanged`; changed content (a raised reward, a new status) is `updated`, and the request is matched again. A request a manager dismissed comes back when the tracker changes it.
- **Removing:** `GET /api/ingest/v1/request-items` and `POST /api/ingest/v1/request-withdrawals` work exactly like `GET /items` and `POST /withdrawals` above, for requests the tracker deleted or no longer aims at the group. The 30% `mass_withdrawal` guard applies only once the source has 20 or more live requests (request lists are short). Sending a withdrawn request again restores it.

**What the core does with a request.** The worker reads it like a sighting up to the variant, with no group-tag check and no claim:

1. **Title:** a manager's answer (**Set title**) first, else the TMDb ID, else the IMDb ID through the catalog. No usable ID → review (`no_external_ids`); an IMDb ID the catalog doesn't know → review (`unknown_title`); disagreeing IDs → review (`conflicting_ids`).
2. **Scope:** a movie, or one season of a series. A series request needs a season (`S02`, "Season 2"; the adapter can send `evidence.season`), else review (`unknown_scope`); several seasons → review (`multi_season`); a scope that contradicts the media type → review (`scope_conflict`); a scope the group doesn't claim → review (`scope_disabled`). An episode request (`S01E05`) counts for its season and is marked with the episode.
3. **Variant:** one fitting variant (and cut or extra, if named) makes it a request for that variant. Dynamic ranges are read as for sightings: a request for `DV HDR` is for Dolby Vision. A name that says nothing about the variant, or leaves several fitting, makes it a request for the title or season as a whole. A variant the group's profile doesn't have (720p when the group claims 1080p and 2160p) → review (`variant_not_claimable`), where a manager can dismiss it.

A request is **open** while the tracker says `open` and Enc0re has found no release for it: a counting release (not withdrawn, see withdrawals above) on its title or season, of its variant if it has one, published after the request minus `matching.tolerance_hours`. The first such release is recorded on the request once. If that release stops counting, the mark is cleared and the next matching release sets it again. The tracker's `pending` and `filled` take a request out of "open" whatever Enc0re has found. Changing the group's variant profile, the group tags or the parser matches every live request again; a manager's dismissal stays until the tracker changes the request.

## What the core does with a sighting

The adapter's job ends at `200`. Afterwards the worker matches each new or changed sighting:

1. **Group:** the evidence group must be one of the instance setting `matching.group_tags`. Not ours → ignored (`not_our_group`). Setting empty → review (`group_tags_unset`), so nothing completes until a manager says which tags are the group's. No group in the name or evidence → review (`no_group`).
2. **Media identity:** TMDb ID, else IMDb ID through the catalog. No usable ID → review (`no_external_ids`); an IMDb ID the catalog doesn't know → review (`unknown_title`); both present and disagreeing → review (`conflicting_ids`).
3. **Scope:** movie → movie claim; season pack → season claim. An episode never completes a season (ignored, `episode`). A multi-season pack → review (`multi_season`). A series without a season number, or a scope that contradicts the media type → review (`unknown_scope`, `scope_conflict`). A scope the group doesn't claim → ignored (`scope_disabled`).
4. **Variant:** evidence projected onto the current profile. A profile attribute the evidence doesn't mention and that has no default → review (`missing_evidence`). No fitting variant → ignored (`variant_not_claimable`). Several → review (`ambiguous_variant`), except that values related by the profile's layers read as the one that carries all the others: `["dv", "hdr10"]` is Dolby Vision when Dolby Vision carries HDR10. When none of them does, they read as the profile's only value that carries them all (`dv` and `hdr10plus` as `dv-hdr10plus`), if there is exactly one. Open claims don't affect the reading. A manager's resolution in review (variant, title, season) wins over the evidence and the external IDs until the item changes.
5. **Release identity:** a sighting joins the release of the same title and season whose name has the same words. Word order, punctuation, accents, case, a file extension and trailing `[tags]` don't matter, and common spellings are one word (`DD+`, `DDP` and `E-AC-3`; `WEB-DL` and `WEBDL`; `HDR` and `HDR10`; `H.265` and `HEVC`, but not `x265`). `REPACK`, the source, the audio and its channels do matter. Names the release's other sightings have count too. Several matches: the one that completed a claim, else the oldest; it keeps its own name.
   - **Read as another variant:** a sighting takes the release's variant when a claim was completed with it, a manager set it, or it is otherwise settled. A more specific reading (HDR10 to Dolby Vision) moves the release up unless one of the first two holds. A manager's correction moves the release, unless a claim was completed with it or another of its sightings was corrected too → review (`release_conflict`).
   - **A release left empty** is removed when its last sighting moved to another release, or was renamed to another group's or a single episode.
   - **The same name on another title or season** → review (`release_conflict`). Exception: when nothing holds that release (no claim was completed with it, and every sighting on it is waiting for matching, as after `enc0re reparse`), the release moves to the new work instead, so a parser fix corrects releases it recorded wrongly. Sightings from an `observe` source don't hold a release against a `trusted` or `review` source either: their reading gives way, the release moves to the trusted reading, and the observe sightings stay on it (same name, same release). An `observe` sighting never moves a release.
6. **Trust:** each source has a mode, set by a manager.
   - `trusted`: on to step 7.
   - `review`: every sighting goes to review (`untrusted_source`). It records nothing until a manager confirms it; a confirmed sighting is then matched as if its source were trusted. Moving a source out of `review` re-matches its waiting sightings under the new mode.
   - `observe`: for cross-posts and archives. The sighting records (or joins) the release like a trusted one, so it counts as an existing release, but it never completes a claim (`observed_only` where it would have, or would have waited on the tolerance window) and never goes to review: what steps 1–5 would send to review is ignored with the same reason. A trusted sighting of the same release later completes the claim as usual.
   - A disabled source's waiting sightings are matched as `review` if the source was `trusted`.
7. **Release and completion:** a matched sighting records (or joins) a release of that unit and variant; releases count for Browse, Suggestions, and the claim form. If the work has an active claim, a sighting published after the claim's creation plus `matching.tolerance_hours` (default 0) completes it (`completed`). Published inside the window around creation → review (`tolerance_window`). Published before it → recorded, claim stays open (`predates_claim`). No active claim → recorded (`no_active_claim`); if an active claim is later edited to that work and variant, the sighting is matched again by the same rules, so a release published after the claim was made completes it. Send `published_at` in UTC or with the tracker's true offset: with the default window of 0, a wrong offset can complete or skip a claim.

Managers see every unresolved sighting with its reason and can confirm it (review-mode sources), complete a claim by hand, dismiss the sighting, or match it again. The reason codes in parentheses are what managers and the API show; adapters never see them.

## Testing an adapter

The [adapter test kit](../../extensions/testing.md) is a separate package (Python 3.12+, pytest, nothing from the core). It runs an adapter against a fake core that applies the rules above (withdrawals and `GET /items` included) and checks that its batches are valid, that a second pass changes nothing, that it resumes from its checkpoint, that a replay from scratch sends identical sightings, that it recovers when a request fails before or after the batch is stored, and that it reports refusals. The core's tests fail when the kit's rules drift from the core's.

## Scheduled jobs

An adapter can report to `PUT /api/ingest/v1/jobs` with its source
bearer token. Send a heartbeat every 15 seconds from the single active runner
for that source, independently of tracker requests. The body is
`{"instance":"<runner UUID>","jobs":{"sweep":{"label":"Sweep","next_at":"<UTC timestamp>"}}}`.
Job keys are lowercase slugs of up to 32 characters. The snapshot lists only
jobs currently supported. Rotate the instance UUID on runner restart.

On start, include a fresh `run_id` UUID, `started_at` and `result: "running"`.
On finish, retain the run ID and send `finished_at`, `duration` in seconds,
and `result: "succeeded"` or `"failed"`. Send only a sanitized `error` summary.
Keep the latest run in subsequent snapshots.

The response has a `pending` list with `job`, `id` and `at`. Submit each
request to the same executor as scheduled work and include its ID as
`request_id` in the run report. The adapter owns execution and scheduling.
Keep scheduled ingestion working if reporting is unavailable or the core
returns 404. Enc0re reports offline after 60 seconds without a heartbeat.

## Status reports

Any extension that authenticates with a source token can report one thing about its own health (a completion consumer does the same with its token: [`POST /api/consumer/v2/status`](completion-event.md#post-apiconsumerv2status-and-post-apiconsumerv2logs)), such as an IRC connection or the age of its last poll. Managers see the reports on **Settings → Overview**. The endpoint is additive: it needs no contract version beyond the source's own.

`POST /api/ingest/v1/status`, `Authorization: Bearer <token>`:

```json
{ "key": "irc", "label": "LST IRC bot", "state": "ok", "detail": "joined #announce", "ttl_seconds": 300 }
```

- `key` (1 to 64 ASCII characters) names the thing, per source. Reporting the same key again replaces the last report. `label` (1 to 80 characters) is what managers read.
- `state` is `ok`, `degraded` or `down`. `detail` is optional text (kept to 500 characters); never put secrets in it.
- `ttl_seconds` (30 to 86,400, default 300) is how long the report counts. After that it shows as **down** and stale, so a dead extension does not look healthy. Report at least twice per TTL.
- Answers `200` with `{"key", "state"}`, or `422` (`invalid_status`) for a bad body and `401` for a bad token. A disabled source's reports are still stored.

## Log reports

An extension can send its own warnings and errors, so admins read them under **Settings → Logs** beside Encore's own, instead of in a container nobody opens. Like status reports, this is additive and needs no contract version beyond the source's own.

`POST /api/ingest/v1/logs`, `Authorization: Bearer <token>`:

```json
{ "entries": [
  { "at": "2026-12-11T10:15:00Z", "level": "error", "logger": "hallowed.lst", "message": "poll failed: HTTP 503", "traceback": "Traceback (most recent call last): ..." }
] }
```

- `entries`: 1 to 100 per request; the body is at most 256 KB (`413` `batch_too_large` beyond that).
- `at` is an RFC 3339 time with an offset (a time in the future is stored as now). `level` is `warning`, `error` or `critical`; lower levels are refused, not dropped silently. `logger` (1 to 128 characters) and `message` are required; `traceback` is optional.
- Messages are cut to 4,000 characters and tracebacks to 16,000. Tokens, authorization headers, passwords and webhook URLs are removed, but never put secrets in a log line.
- The component shown in the viewer is the source's `name`. Identical messages within a minute (digits ignored) are stored once with a count.
- Each source may store **600 entries per hour**. Beyond that, entries are dropped and one warning ("N log entries dropped") appears in their place; the answer says how many.
- Answers `200` with `{"stored", "dropped"}`, or `422` (`invalid_logs`) for a bad body and `401` for a bad token. Send a batch at most every few seconds, never block your own work on it, and drop the batch if the request fails: the extension's own output stays the complete record.

