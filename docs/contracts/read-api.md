# Read API 1.8

Status: **stable**. Changes follow the [compatibility](extensions.md#compatibility) and [deprecation](extensions.md#deprecation-policy) policy: a minor version only adds, and an old major stays supported for at least 12 months. `GET /api/version` lists the versions a core supports under `contracts.read_api`.

The read API is for members' own tools: an uploader plugin, a script, a bot. The most common use is `GET /api/v1/me`, which answers "is the person running this tool an active member of this group?". It is read-only: a token can't create or change claims, settings or members.

## Tokens

- A member creates a **personal API token** on **Account → API tokens**: a name (up to 64 characters), shown once. Up to 5 per member. The page shows when each was created and last used (updated at most once a minute), and revokes them.
- Admins see each member's tokens (names and dates, never the token) under **Members** and can revoke them. Deactivating a member revokes all of their tokens; reactivating them does not bring the tokens back.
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
| 404 | `module_disabled` | `/tools` while the group's Tools module is off (1.6). |

## Endpoints

### `GET /api/v1/me`

The token's member. `200` means an active member; `401` means not (or no longer).

```json
{
  "id": 12,
  "username": "ann",
  "role": "member",
  "account_role": "member",
  "member_since": "2026-11-02T18:04:11.201Z",
  "group": { "name": "My Group" },
  "contribution": { "active_points": 12.5, "all_time_points": 140, "status": "on_track" },
  "labels": [{ "name": "Encoder", "color": "#3f9f6b", "icon": "film" }]
}
```

`role` is `member` or `manager`. Admins are reported as `manager` in this field for compatibility. `account_role` (1.8) is the current account role: `member`, `manager`, or `admin`. `contribution` (1.3) is `null` while the group doesn't track contribution; otherwise the member's active points (within the group's window), all-time points and `status`: `on_track`, `at_risk` (below the minimum once points falling off soon are gone), `below`, or `new` (joined recently, so not yet held to the minimum).

`labels` (1.4) are the member's labels in the group's display order: name, colour (`#rrggbb`) and a [Lucide](https://lucide.dev) icon name or `null`. Only labels members can see are listed, even when the member is a manager. Empty when they have none.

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
  ],
  "blocks": [
    { "season_number": 2, "reason": "No usable source yet.", "blocked_at": "2026-12-03T21:00:00Z" }
  ]
}
```

- `in_catalog` is `false` for a title that left the catalog but still has claims; then the catalog fields are `null` and `title` is the name recorded with a claim.
- `seasons` (series only) are TMDB's seasons plus any season with a claim or a release that TMDB doesn't list (`listed: false`). Movies have `[]`.
- `variants` are the group's claimable variants in the manager's order. Since 1.2 they are followed by the qualified variants (a cut or an extra added to a variant, e.g. `{"key": "cut=directors|res=1080p", "label": "1080p · Director's Cut"}`) that have an active claim or a release on this title, and only those.
- `works` has one entry per season (or one for a movie, with `season_number: null`) per variant. `state` is `released` when a release of that work exists, else `claimed` when it has an active claim, else `open`, as on Browse. A work can be both released and claimed (when the group only warns about existing releases): `released` and `claim` give both. A qualified variant (1.2) has entries only for the seasons where it has a claim or a release.
- `releases` lists every release recorded for the title, oldest first per season. `name` can be `null` for a release recorded without one.
- `blocks` (1.5) are managers' blocks on new claims: `season_number: null` blocks the whole title, a number blocks that season. A blocked work can't be claimed; its active claims stay and its `state` is unchanged. Who blocked it is not given. Empty when there are none.

### `GET /api/v1/releases` (1.1)

The group's recorded releases, newest first (by the earliest reported publication time), with the sources each was seen on. The members' **Releases** page shows the same list.

A release whose every sighting its source withdrew (release source contract 1.3) is left out here, from `/titles` (`releases`, `released`), and wherever else releases count; `seen_on` lists only sources that still have it, and `seen_on` / `not_seen_on` filter on those.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `q` | none | The title (current or original) or the release name contains this, case-insensitive. Up to 100 characters. |
| `media_type` | any | `movie` or `tv` |
| `variant_key` | any | One variant, e.g. `res=2160p`. Also finds that variant's qualified releases (`cut=directors|res=2160p`) since 1.2; a qualified key finds only itself. |
| `seen_on` | any | A source's `source` name: only releases seen there |
| `not_seen_on` | none | A source's `source` name: only releases not seen there (yet). With `seen_on`, "on X but not on Y". |
| `page` | 1 | 1 or more |
| `page_size` | 50 | 1 to 100 |

```json
{
  "total": 1,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": 7,
      "media_type": "tv",
      "tmdb_id": 100,
      "season_number": 1,
      "variant_key": "res=2160p",
      "variant_label": "2160p",
      "title": "The Show",
      "poster_path": "/abc.jpg",
      "name": "The.Show.S01.2160p.WEB-DL-GRP",
      "group_tag": "GRP",
      "published_at": "2026-10-01T08:00:00Z",
      "first_seen_at": "2026-10-01T08:05:12Z",
      "seen_on": [
        { "source": "tracker", "source_label": "My tracker", "url": "https://tracker.example/torrents/123", "published_at": "2026-10-01T08:00:00Z" },
        { "source": "archive", "source_label": "Cross-posts", "url": null, "published_at": "2026-10-02T11:30:00Z" }
      ]
    }
  ]
}
```

- `seen_on` has one entry per sighting, oldest first; a source can appear more than once. A sighting a manager dismissed is left out, and a sighting from a source in review mode appears only once a manager confirms it. A release can have an empty `seen_on` (recorded before sources existed, or every sighting dismissed).
- `source` is the source's stable name; `source_label` is for people and may change.
- `title` is the catalog's current title, else the name recorded with the release. `published_at` can be `null` for a release recorded without sightings; `first_seen_at` is when the core first recorded it.
- An unknown source name in `seen_on` matches nothing; in `not_seen_on`, everything.

### `GET /api/v1/tools` (1.6)

The group's tools (Tools module) in the managers' order, each with its newest release. A tool can use it to check that the member runs the newest version. `404 module_disabled` while the module is off.

```json
[
  {
    "id": 3,
    "name": "Encode helper",
    "download_url": "https://example.org/encode-helper",
    "latest": { "version": "2.4.0", "important": true, "created_at": "2026-12-01T20:15:00-05:00" },
    "up_to_date": false
  }
]
```

- `latest` is the most recently published release (versions are free text and never compared), or `null` when the tool has none.
- `up_to_date` says whether the token's member ticked "I'm up to date" on the newest release. It is `true` for a tool without releases and `null` while the group has acknowledgments turned off.
- `download_url` may be `null`. Descriptions and changelogs are on the site's **Tools** page, not here.

### `GET /api/v1/requests` (1.7)

Tracker requests that release sources sent, open ones first (highest reward, then oldest). `status` is `open` (the default), `pending`, `filled` or `all`; `media_type`, `source` (the source's name), `page` and `page_size` (at most 100) narrow and page it, as for `/releases`.

```json
{
  "total": 1,
  "page": 1,
  "page_size": 50,
  "items": [
    {
      "id": 8,
      "source": "tracker",
      "source_label": "Tracker",
      "name": "Some Movie 2010 2160p",
      "url": "https://tracker.example/requests/8812",
      "requested_at": "2026-12-01T20:00:00-05:00",
      "status": "open",
      "fulfilled": false,
      "claimed_on_tracker": false,
      "reward": { "amount": 125000.0, "unit": "BON" },
      "matched": true,
      "media_type": "movie",
      "tmdb_id": 550,
      "title": "Some Movie",
      "season_number": null,
      "episode_number": null,
      "variant_key": "res=2160p",
      "variant_label": "2160p",
      "claimed_by": null
    }
  ]
}
```

- `status` is the tracker's, except that an `open` request the group already released becomes `filled` with `fulfilled: true`.
- `matched` is `false` while the request has no title yet; `media_type`, `tmdb_id`, `title`, `season_number`, `episode_number`, `variant_key`, `variant_label` and `claimed_by` are then `null`.
- `variant_key` is `null` when the request names no variant: it asks for the title or season as a whole.
- `claimed_by` is a member with an active claim on the request's title, season and variant (any variant, for a whole-title request). Requests a manager dismissed or a source withdrew are not listed.

## Versions

| Version | Core | Change |
| --- | --- | --- |
| 1.0 | 0.1.0 | First version: `/me`, `/claims`, `/titles/{media_type}/{tmdb_id}`. |
| 1.1 | 0.1.0 | `GET /api/v1/releases`. |
| 1.2 | 0.1.0 | Qualified variants (cuts, extras; decision 0003): `/titles` lists those with a claim or a release after the base variants, and the `variant_key` filter of `/releases` also finds a variant's qualified releases. Variant keys and labels may carry a qualifier anywhere (`/claims`, `/releases`). |
| 1.3 | 0.1.0 | `/me` adds `contribution` (decision 0004). |
| 1.4 | 0.1.0 | `/me` adds `labels` (member labels). |
| 1.5 | 0.1.0 | `/titles` adds `blocks` (blocked titles). |
| 1.6 | 0.1.0 | `GET /api/v1/tools` (Tools module). |
| 1.7 | 0.1.0 | `GET /api/v1/requests` (tracker requests). |
| 1.8 | 0.1.0 | `/me` adds `account_role`. |
