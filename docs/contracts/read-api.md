# Read API 1.0

Status: **stable**. Changes follow the [compatibility](extensions.md#compatibility) and [deprecation](extensions.md#deprecation-policy) policy: a minor version only adds, and an old major stays supported for at least 12 months. `GET /api/version` lists the versions a core supports under `contracts.read_api`.

The read API is for members' own tools: an uploader plugin, a script, a bot. The most common use is `GET /api/v1/me`, which answers "is the person running this tool an active member of this group?". It is read-only: a token can't create or change claims, settings or members.

## Tokens

- A member creates a **personal API token** on **Account → API tokens**: a name (up to 64 characters), shown once. Up to 5 per member. The page shows when each was created and last used (updated at most once a minute), and revokes them.
- Managers see each member's tokens (names and dates, never the token) under **Members** and can revoke them. Deactivating a member revokes all of their tokens; reactivating them does not bring the tokens back.
- A token looks like `pt_` followed by 43 characters. The core stores only its SHA-256.
- Send it as `Authorization: Bearer pt_…`. It is accepted under `/api/v1/` and nowhere else: not by the browser API under `/api/`, not as a release source token. The read API in turn never accepts the browser's session cookie. There is no cookie, so there is no CSRF header.
- Wrong tokens count toward the same per-address limit as failed logins (10 in 15 minutes). Past it, every request with a bearer token from that address gets `429` until the oldest failure leaves the window. A valid token does not reset the count.

## Conventions

- Responses are JSON with `Cache-Control: no-store`. Times are ISO 8601 with an offset, which is the server's time zone (e.g. `-05:00`), so compare them as times, not as strings. Dates are `YYYY-MM-DD`.
- Clients must ignore fields they don't know: a minor version may add some.
- Errors carry `{"detail": {"code": "...", "message": "..."}}`. `message` is for people and may change; `code` is stable. A query parameter of the wrong type or out of range gets FastAPI's `422` with `detail` as a list instead.

| Status | Code | When |
| --- | --- | --- |
| 401 | `token_required` | No `Authorization: Bearer …` header (a session cookie alone counts as none). `WWW-Authenticate: Bearer`. |
| 401 | `invalid_token` | An unknown or revoked token, or its member is deactivated. |
| 429 | `rate_limited` | Too many wrong tokens or failed logins from this address. `Retry-After` gives the seconds to wait. |
| 404 | `not_found` | The title is not in the catalog and has no claims. |

## Endpoints

### `GET /api/v1/me`

The token's member. `200` means an active member; `401` means not (or no longer).

```json
{
  "id": 12,
  "username": "ann",
  "role": "member",
  "member_since": "2026-11-02T18:04:11.201Z",
  "group": { "name": "My Group" }
}
```

`role` is `member` or `manager`.

### `GET /api/v1/claims`

The token owner's claims, newest first.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `state` | all | `active`, `completed`, `canceled` or `expired` |
| `page` | 1 | 1 or more |
| `page_size` | 50 | 1 to 100 |

```json
{
  "total": 2,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": 41,
      "media_type": "tv",
      "tmdb_id": 100,
      "season_number": 2,
      "variant_key": "res=1080p",
      "variant_label": "1080p",
      "title": "The Show",
      "state": "completed",
      "created_at": "2026-11-20T10:00:00Z",
      "renewed_at": null,
      "expires_at": "2026-12-20T10:00:00Z",
      "closed_at": "2026-11-28T21:13:00Z",
      "close_reason": null,
      "completion": {
        "mode": "automatic",
        "release_name": "The.Show.S02.1080p.WEB-DL-GRP",
        "source": "My tracker",
        "published_at": "2026-11-28T21:10:00Z",
        "url": "https://tracker.example/torrents/123"
      }
    }
  ]
}
```

- `season_number` is `null` for a movie. It is the release's own numbering (decision 0002), which may be a season TMDB doesn't list.
- `title` is the name recorded when the claim was made.
- `expires_at` is `null` for a claim that never expires. On a closed claim it is the expiry it had when it closed.
- `completion` is `null` unless the claim is `completed`. `mode` is `automatic` (a release source saw the release) or `manual` (a manager completed it); a manual completion may have no release.

### `GET /api/v1/titles/{media_type}/{tmdb_id}`

What the title page shows: the title, its seasons, and each variant's state. `media_type` is `movie` or `tv`.

```json
{
  "media_type": "tv",
  "tmdb_id": 100,
  "title": "The Show",
  "original_title": "The Show",
  "release_date": "2020-01-15",
  "poster_path": "/abc.jpg",
  "imdb_id": "tt0000100",
  "in_catalog": true,
  "seasons": [
    { "season_number": 1, "name": "Season 1", "episode_count": 10, "air_date": "2020-01-15", "listed": true }
  ],
  "variants": [ { "key": "res=1080p", "label": "1080p" } ],
  "works": [
    {
      "season_number": 1,
      "variant_key": "res=1080p",
      "state": "claimed",
      "released": false,
      "claim": { "id": 41, "member": "ann", "created_at": "2026-11-20T10:00:00Z", "expires_at": "2026-12-20T10:00:00Z" }
    }
  ],
  "releases": [
    { "id": 7, "season_number": 1, "variant_key": "res=2160p", "name": "The.Show.S01.2160p-GRP", "first_seen_at": "2026-10-01T08:00:00Z" }
  ]
}
```

- `in_catalog` is `false` for a title that left the catalog but still has claims; then the catalog fields are `null` and `title` is the name recorded with a claim.
- `seasons` (series only) are TMDB's seasons plus any season with a claim or a release that TMDB doesn't list (`listed: false`). Movies have `[]`.
- `variants` are the group's claimable variants in the manager's order.
- `works` has one entry per season (or one for a movie, with `season_number: null`) per variant. `state` is `released` when a release of that work exists, else `claimed` when it has an active claim, else `open`, as on Browse. A work can be both released and claimed (when the group only warns about existing releases): `released` and `claim` give both.
- `releases` lists every release recorded for the title, oldest first per season. `name` can be `null` for a release recorded without one.

## Versions

| Version | Core | Change |
| --- | --- | --- |
| 1.0 | next release after 0.1.0 | First version: `/me`, `/claims`, `/titles/{media_type}/{tmdb_id}`. |

Planned additions (minor versions): `GET /api/v1/releases` (the members' releases list, with observe-only sources), member labels and contribution standing on `/me` when those modules exist.
