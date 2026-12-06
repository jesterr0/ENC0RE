# Scope: observe-only sources and the releases list

Status: **built** (2026-12-03).

**What differed from the draft:**
- The read API endpoint shipped here as read API 1.1, not in read API 1.0 (personal API tokens).
- Release source contract 1.1: `GET /api/ingest/v1/source` adds `mode` and keeps `trusted` (true only in `trusted` mode). A batch's response now carries the batch's own contract version.
- A sighting a manager dismissed is not a "seen on" badge and doesn't count for the seen-on filters.
- Changing a source's mode re-matches only its sightings waiting for confirmation (when leaving `review`); settled sightings keep their outcome. A manager can still confirm or "Complete claim…" an `observed_only` sighting by hand.
- A disabled `trusted` source's queued sightings are matched as `review` (as before).
- One exception to "no review items": a sighting whose matching keeps raising (5 attempts) still goes to review as `error`, whatever its source's mode, since it signals a fault rather than a release.
- The browser's source list keeps a derived `trusted` field next to `mode`, so the upgrade check's before/after comparison still works.

## Problem

A source is trusted (its sightings can complete claims) or untrusted (every sighting waits in review until a manager confirms it). A group that also tracks where its releases are cross-posted, or imports an archive of old sightings, has thousands of items that should be visible but should neither complete claims nor fill the review queue. Members also have no list of the group's releases: **Releases** today is the managers' review page.

## Proposal

**Source mode** replaces the `trusted` flag with three values (migration maps `true` → `trusted`, `false` → `review`):

| Mode | Records the release | Counts as an existing release | Completes claims | Review items |
| --- | --- | --- | --- | --- |
| `trusted` | yes | yes | yes | only for unresolved matches |
| `review` (today's untrusted) | after a manager confirms | after confirmation | after confirmation | every sighting |
| `observe` (new) | yes | yes (owner, 2026-12-03) | never | none: unresolved sightings are kept as `ignored` with their reason, visible on the source's page |

- An observe sighting that would have completed a claim is recorded as the release only (`observed_only`, a new reason code). If a trusted source later sees the same release, that sighting completes the claim as usual.
- The checks still run (group tag, identity, scope, variant), so other groups' releases and junk stay out of the list.

**Members' releases list** (`/releases` for members; the review page moves to `/releases/review`, with a redirect):

- The group's recorded releases, newest first: title, season, variant, release name, and a badge per source it was seen on (link to each sighting's URL).
- Search by title or name; filter by media type, variant, **seen on** source, and **not seen on** source (the "on X but not on Y yet" view).
- Read API counterpart with personal API tokens (`GET /api/v1/releases` with the same filters).

## Decided

Observe sightings count as an existing release on Browse, Suggestions and the claim form (owner, 2026-12-03): they pass the same group and identity checks, and the work exists. Review-mode sightings still count only after a manager confirms them.

## Tests

Mode migration; observe never completes (also concurrently with a trusted sighting of the same release, which does); no review items from observe; badges merge sightings from several sources on one release; seen-on / not-seen-on filters with pagination totals; permissions for the moved review page.

## Estimate

2–3 days.
