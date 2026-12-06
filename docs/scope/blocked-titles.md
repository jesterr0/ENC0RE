# Scope: blocked titles

Status: **built** 2026-12-03 (owner took all three recommendations: title or one season, active claims stay, members see the reason). Differences from this note: the claim error code is `title_blocked` (the check endpoint already had a `blocked` field for any rule that stops a claim); unblocking on the title page has no confirmation; the title page shows a season's badge only when the whole title isn't blocked (the banner already says so).

## Problem

Some titles should not be worked on: a title the group has decided to skip, one with no usable source, one another group has asked to leave alone. Today a manager can only tell members in chat, and nothing stops a claim or keeps the title out of Suggestions. A manager needs to block a title, say why, and lift the block later.

A block stops new work. It is not a release rule and not a permission: it does not touch releases, sightings or history.

## Proposal

**Blocking (managers).** A block names a title (a movie, or a whole series) and, for a series, optionally one season. It has a reason (1–500 characters, required) and records who blocked it and when. One block per title or season; blocking again edits the reason. Unblocking deletes the block. The title must be in the catalog, as for a claim; a season need not be listed by TMDB (decision 0002).

Where managers do it:
- **Title page:** a "Block claims" button (and "Edit block" / "Unblock" once blocked), with the reason field. For a series it offers the whole series or one season.
- **Settings → Blocked titles:** the list of blocks (title, season, reason, by whom, when) with edit and unblock, newest first, paged.

**Effects.**
- **Claims:** `check_work()` refuses a blocked unit before any other rule: `ClaimError(409, "title_blocked", <reason>)`. The claim dialog shows the reason instead of the form. A series block covers every season and every variant; a season block covers that season's variants.
- **Existing active claims stay** (decision 2). Blocking shows how many active claims the title has, with a link to them; a manager cancels them by hand if they should go. Renew and extend still work on them.
- **Browse:** blocked units still show (members should see why a title is missing from Suggestions), with a "Blocked" badge and the reason as its tooltip. The "Needs" filter leaves them out, so they never count as open work.
- **Suggestions:** left out, through the same `browse()` query (a `NOT EXISTS` on the block table, next to `hidden_for`).
- **Title page:** a banner with the reason, for everyone.
- **Releases and sightings:** unchanged. A sighting still records a release and still completes an existing active claim.
- **Reason visibility:** members see the reason (decision 3).

**Read API 1.5.** `GET /api/v1/titles/{media_type}/{tmdb_id}` adds `blocks: [{season_number, reason, blocked_at}]` (empty when none; `season_number` null for a whole-title block). `blocked_by` is left out: the read API never names managers' actions. This is a minor version change.

**Storage.** Migration `0008`: `title_block` (id, media_type, tmdb_id, season_number NULL = whole title, reason, blocked_by → `app_user` ON DELETE SET NULL, blocked_at, updated_at). Unique on (media_type, tmdb_id, coalesce(season_number, -1)). No foreign key to the catalog, since a refresh swaps the catalog tables.

**API (browser).**
- `GET /api/blocks` (managers): the list, paged.
- `PUT /api/blocks` (managers): body `{media_type, tmdb_id, season_number, reason}`; creates or updates.
- `DELETE /api/blocks/{id}` (managers).
- `GET /api/titles/{media_type}/{tmdb_id}/history` (the title page's call) gains `blocks`, for everyone.
- `BrowseItem` gains `blocked_reason` (null when not blocked).

## Decisions (owner, 2026-12-03)

1. **Granularity:** a whole title, or one season of a series. Per-variant blocks are out of scope.
2. **Active claims when a title is blocked:** they stay; the block shows their count.
3. **Reason:** members see it.

## Out of scope

- Per-variant blocks ("no 2160p of this title").
- Blocking by rule (genre, year, company) or in bulk.
- Expiring blocks.
- Blocking titles not in the catalog.
- Events for consumers: the outbox is per claim. Add `title.blocked` with the Tools module's event work if a consumer needs it.
- A history of past blocks (unblocking deletes the row).

## Tests

- **Claims:** a blocked title refuses a claim with `title_blocked` and the reason, before `taken` and `limit_reached`; a season block refuses that season only; a series block refuses every season and variant; unblocking allows the claim again; renew still works on a claim made before the block.
- **Browse and Suggestions:** a blocked unit is out of "needs" and Suggestions and keeps its badge in "all".
- **Permissions:** members get 403 on `PUT` and `DELETE`; anonymous gets 401; a member sees the reason on the title page.
- **Validation:** reason required and at most 500 characters; unknown title 404; a season on a movie 422; blocking twice updates the one row.
- **Read API:** `/titles` exact keys include `blocks`.
- **Releases:** a sighting on a blocked title still completes an active claim.

## Estimate

About 1 day: half a day backend and tests, half a day frontend (title page, claim dialog, Browse badge, Settings list).
