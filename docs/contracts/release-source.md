# Release source contract 1.0 (draft)

Status: **draft**. Milestone 3 builds the reference adapter against it. Milestone 4 stabilizes it and sets the deprecation window. Until then a minor version may still change.

A release source is a separately installed adapter that reads a tracker and tells the core which releases it saw. The core decides what a sighting means (matching), never the adapter. An adapter needs no core tables, no ORM models, and no code in this repository.

## Versioning

- Every request body carries `"contract": "1.0"`. The core accepts any `1.x` whose minor version it knows. An unknown major version, or a newer minor, gets `422` with code `unsupported_contract` and the list of supported versions.
- Within a major version the core only adds optional fields. Adapters must ignore response fields they don't know. The core ignores request fields it doesn't know, so an adapter written for `1.1` still talks to a `1.0` core (the extra fields are dropped).

## Transport

Two entry points share one implementation (`claims.ingest.submit`):

1. **HTTP** (adapters running anywhere):
   - `POST /api/ingest/v1/sightings`: submit a batch.
   - `GET /api/ingest/v1/source`: who am I, is the token valid, what is my checkpoint.
   - Auth: `Authorization: Bearer <token>`. A manager creates the source and is shown the token once. The core stores only its SHA-256. Rotating it invalidates the old token immediately. These endpoints use no cookie, so they need no CSRF header.
2. **Python** (an adapter installed in the core's environment): `claims.ingest.submit(db, source_id, batch)`. Same validation, same result. The caller owns the transaction.

## Batch

```json
{
  "contract": "1.0",
  "checkpoint": "opaque string, optional, max 1024 chars",
  "sightings": [ { ...sighting... } ]
}
```

- 1 to 500 sightings, each `source_item_id` at most once per batch. A batch is all-or-nothing: if one sighting is invalid, nothing is stored, the checkpoint does not move, and the response lists every problem.
- `checkpoint` is stored in the same transaction as the sightings. An adapter that polls should send its next cursor here and read it back from `GET /source` after a restart. The core never interprets it. Sending no checkpoint leaves the stored one unchanged.

### Sighting

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `source_item_id` | string, 1 to 255 chars | yes | The tracker's own ID for this item (torrent ID, post ID). Unique per source. |
| `raw_name` | string, 1 to 512 chars | yes | The release name exactly as the tracker shows it. Kept forever so the parser can re-read it. |
| `published_at` | RFC 3339 timestamp **with offset** | yes | When the tracker says the release was published. A timestamp without an offset is rejected. |
| `url` | string, max 2048 chars | no | Link to the item on the tracker, shown to managers. `http` or `https` only. |
| `external_ids` | object | no | See below. Without any usable ID the sighting can't be matched and goes to review. |
| `evidence` | object | no | Structured facts the adapter knows better than the parser. See below. |

`external_ids`:

| Field | Type | Meaning |
| --- | --- | --- |
| `tmdb` | `{"media_type": "movie" \| "tv", "id": int}` | TMDb identity. TMDb IDs are only unique per media type, so both are required. |
| `imdb` | string `tt` + digits | Resolved through the catalog's IMDb IDs. |
| `tvdb` | int | Stored. Not used for matching in 1.0 (the catalog has no TVDB IDs). |

`evidence` (every field optional; a field the adapter sends wins over the parser's value for that field only):

| Field | Type | Meaning |
| --- | --- | --- |
| `group` | string | Release group tag, compared case-insensitively. |
| `scope` | `movie` \| `season` \| `episode` \| `multi_season` | What the release covers. |
| `season` | int ≥ 0 | Season number for `season` and `episode`. |
| `episode` | int ≥ 0 | Episode number for `episode`. |
| `resolution` | string or list | Fills profile attribute `res`. |
| `dynamic_range` | string or list | Fills profile attribute `dr`. |
| `cut` | string or list | Fills profile attribute `cut`. |
| `attributes` | object `{attr: string \| list}` | Any other profile attribute, by the profile's attribute key. |

A list means "one of these, I don't know which". Values use the same slug form as variant profiles (`[a-z0-9][a-z0-9-]*`). Well-known values the default parser emits:

| Attribute | Values |
| --- | --- |
| `res` | `480p`, `576p`, `720p`, `1080p`, `2160p`, `4320p` |
| `dr` | `hdr`, `hdr10plus`, `dv`, `hlg` (the parser never infers `sdr`; set a profile default instead) |
| `cut` | `theatrical`, `extended`, `directors`, `unrated`, `uncut`, `imax` |
| `source` | `remux`, `bluray`, `webdl`, `webrip`, `hdtv`, `dvd` |

A variant profile that wants automatic matching should use these attribute keys. An attribute the evidence doesn't mention takes the profile attribute's `default`. Without a default the sighting goes to review.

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
| 413 | `batch_too_large` | Body over 2 MB. |
| 422 | `unsupported_contract` | See Versioning. |
| 422 | `invalid_batch` | `errors` lists `{index, field, message}` for every bad sighting. |

Any `5xx` or network error: nothing is guaranteed stored. Resend the same batch; replays are safe.

## Replay and updates

- Sending the same `(source, source_item_id)` again with identical content changes nothing (`unchanged`).
- Sending it with different content (a renamed release, a corrected external ID) updates the stored sighting (`updated`). If that sighting has not completed a claim, it is matched again. A completion is never undone by a later update; a manager sees the change in review.
- Several sources may report the same release. Each keeps its own sighting.

## What the core does with a sighting

The adapter's job ends at `200`. Afterwards the worker matches each new or changed sighting (PROJECT_PLAN.md, "Matching behavior"):

1. **Group:** the evidence group must be one of the instance setting `matching.group_tags`. Not ours → ignored. Setting empty → review (`group_tags_unset`), so nothing completes until a manager says which tags are the group's.
2. **Media identity:** TMDb ID, else IMDb ID through the catalog. Both present and disagreeing → review.
3. **Scope:** movie → movie claim; season pack → season claim. An episode never completes a season (ignored). A multi-season pack → review.
4. **Variant:** evidence projected onto the current profile. No fitting variant → ignored. Several → review.
5. **Trust:** a sighting from a source that is not **trusted** → review (`untrusted_source`). It records nothing until a manager confirms it; a confirmed sighting is then matched as if its source were trusted. Marking a source trusted re-matches its waiting sightings.
6. **Release:** a matched sighting records (or joins) a release of that unit and variant. Releases count for Browse, Suggestions, and the claim form.
7. **Completion:** a sighting published after the active claim's creation plus `matching.tolerance_hours` (default 0) completes the claim. Published inside the window around creation → review. Published before it → recorded, claim stays open. Send `published_at` in UTC or with the tracker's true offset: with the default window of 0, a wrong offset can complete or skip a claim.

Managers see every unresolved sighting with its reason and can confirm it (untrusted sources), complete a claim by hand, dismiss the sighting, or match it again.
