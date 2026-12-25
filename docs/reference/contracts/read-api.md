# Read API 1.4

Status: **stable**. Changes follow the [compatibility](extensions.md#compatibility) and [deprecation](extensions.md#deprecation-policy) policy: a minor version only adds, and an old major stays supported for at least 12 months. `GET /api/version` lists the versions a core supports under `contracts.read_api`.

The read API is for members' own tools: an uploader plugin, a script, a bot. The most common use is `GET /api/v1/me`, which answers "is the person running this tool an active member of this group?". A token is read-only unless it was created with write access (1.1): then it can also change the member's own checklists and claims, never settings or other members. Both are described under [Writing](#writing-11).

## Tokens

- A member creates a **personal API token** on **Account → API tokens**: a name (up to 64 characters) and an access level, **read-only** or **read and write**. The token is shown once. Tokens created before 1.1 are read-only. Up to 5 per member. The page shows when each was created and last used (updated at most once a minute), and revokes them.
- Admins see each member's tokens (names and dates, never the token) under **Members** and can revoke them. Deactivating a member revokes all of their tokens; reactivating them does not bring the tokens back.
- Password recovery and changes to two-factor enrollment revoke existing personal tokens. Create replacements from **Account → API tokens**.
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
| 403 | `two_factor_setup_required` | The member must enroll in two-factor login before using their token. |
| 403 | `write_scope_required` | A read-only token called a route that changes something. |
| 403 | `forbidden` | The member may view the checklist but not change it. |
| 429 | `rate_limited` | Too many wrong tokens or failed logins from this address. `Retry-After` gives the seconds to wait. |
| 404 | `not_found` | The title is not in the catalog and has no claims. |
| 404 | `module_disabled` | `/tools`, `/plugins.json` or `/files` while the group's Tools module is off. |
| 404 | `not_found` | Also: a checklist or claim the member can't see or doesn't own, or a file that was removed. |

## Endpoints

### `GET /api/v1/me`

The token's member. `200` means an active member with access. Check the authentication errors above for `401` and `403`.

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

`role` is `member` or `manager`. Admins are reported as `manager` in this field for compatibility. `account_role` is the current account role: `member`, `manager`, or `admin`. `contribution` is `null` while the group doesn't track contribution; otherwise the member's active points (within the group's window), all-time points and `status`: `on_track`, `at_risk` (below the minimum once points falling off soon are gone), `below`, or `new` (joined recently, so not yet held to the minimum).

`labels` are the member's labels in the group's display order: name, colour (`#rrggbb`) and a [Lucide](https://lucide.dev) icon name or `null`. Only labels members can see are listed, even when the member is a manager. Empty when they have none.

### `GET /api/v1/claims`

The token owner's claims, newest first.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `state` | all | `active`, `completed`, `canceled` or `expired` |
| `page` | 1 | 1 or more |
| `page_size` | 50 | 1 to 100 |
| `include` | none | `attributes` adds each claim's `attributes` and `qualifiers` (1.2) |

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
      },
      "public_label": null
    }
  ]
}
```

- `season_number` is `null` for a movie. It is the release's own numbering (decision 0002), which may be a season TMDB doesn't list.
- `title` is the name recorded when the claim was made.
- `variant_key` is `key=value` pairs joined by `|`, sorted by key, every key and value a lower-case slug (`cut=directors|dr=hdr10|res=2160p`). The keys and values are the group's own variant profile, so they differ between groups. `variant_label` is for people and may change; read `attributes` and `qualifiers` rather than parsing it.
- `expires_at` is `null` for a claim that never expires. On a closed claim it is the expiry it had when it closed.
- `completion` is `null` unless the claim is `completed`. `mode` is `automatic` (a release source saw the release) or `manual` (a manager completed it); a manual completion may have no release.
- `public_label` (1.4) is free text the member put on the claim for others to read, such as `REPACK`: up to 40 characters, or `null`. It says nothing about which release completes the claim. Escape it like any text people type.

#### `include=attributes` (1.2)

With `?include=attributes` each claim also carries `attributes` (the base variant: resolution, dynamic range, …) and `qualifiers` (the optional ones: cut, extra), each a list in the group's profile order:

```json
"variant_key": "extra=imax|res=2160p",
"variant_label": "2160p · IMAX",
"attributes": [{ "key": "res", "label": "Resolution", "value": "2160p", "value_label": "2160p" }],
"qualifiers": [{ "key": "extra", "label": "Extra", "value": "imax", "value_label": "IMAX" }]
```

`key` and `value` are the stable parts of `variant_key`; `label` and `value_label` are for people and may change. A claim whose key the profile no longer fits (it waits in review to be re-keyed) lists what the profile doesn't know under `attributes`, last, with the raw key and value as labels. Without `include` neither field is present. Other values of `include` are a `422`.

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
      "claim": { "id": 41, "member": "ann", "created_at": "2026-11-20T10:00:00Z", "expires_at": "2026-12-20T10:00:00Z", "public_label": "REPACK" }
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
- `variants` are the group's claimable variants in the manager's order, followed by the qualified variants (a cut or an extra added to a variant, e.g. `{"key": "cut=directors|res=1080p", "label": "1080p · Director's Cut"}`) that have an active claim or a release on this title, and only those.
- `works` has one entry per season (or one for a movie, with `season_number: null`) per variant. `state` is `released` when a release of that work exists, else `claimed` when it has an active claim, else `open`, as on Browse. A work can be both released and claimed (when the group only warns about existing releases): `released` and `claim` give both. `claim.public_label` (1.4) is the claim's public label or `null`, as in `GET /claims`. A qualified variant has entries only for the seasons where it has a claim or a release.
- `releases` lists every release recorded for the title, oldest first per season. `name` can be `null` for a release recorded without one.
- `blocks` are managers' blocks on new claims: `season_number: null` blocks the whole title, a number blocks that season. A blocked work can't be claimed; its active claims stay and its `state` is unchanged. Who blocked it is not given. Empty when there are none.

### `GET /api/v1/releases`

The group's recorded releases, newest first (by the earliest reported publication time), with the sources each was seen on. The members' **Releases** page shows the same list.

A release whose every sighting its source withdrew (see the release source contract) is left out here, from `/titles` (`releases`, `released`), and wherever else releases count; `seen_on` lists only sources that still have it, and `seen_on` / `not_seen_on` filter on those.

| Parameter | Default | Meaning |
| --- | --- | --- |
| `q` | none | The title (current or original) or the release name contains this, case-insensitive. Up to 100 characters. |
| `media_type` | any | `movie` or `tv` |
| `variant_key` | any | One variant, e.g. `res=2160p`. Also finds that variant's qualified releases (`cut=directors|res=2160p`); a qualified key finds only itself. |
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

### `GET /api/v1/tools`

The group's tools (Tools module) in the managers' order, each with its newest release. A tool can use it to check that the member runs the newest version. `404 module_disabled` while the module is off.

```json
[
  {
    "id": 3,
    "name": "Encode helper",
    "download_url": "https://example.org/encode-helper",
    "latest": {
      "version": "2.4.0",
      "important": true,
      "created_at": "2026-12-01T20:15:00-05:00",
      "files": [
        { "name": "helper-2.4.0.zip", "size": 48213, "sha256": "9f2c…", "url": "/api/v1/files/12/helper-2.4.0.zip" }
      ]
    },
    "up_to_date": false
  }
]
```

- `latest` is the most recently published release (versions are free text and never compared), or `null` when the tool has none.
- `up_to_date` says whether the token's member ticked "I'm up to date" on the newest release. It is `true` for a tool without releases and `null` while the group has acknowledgments turned off.
- `files` (1.3) are the files uploaded with that release; `url` is a path on this site, for the same token. Empty when it has none.
- `download_url` may be `null`. Descriptions and changelogs are on the site's **Tools** page, not here.

### `GET /api/v1/files/{id}/{name}` (1.3)

A file of a published release, as `application/octet-stream`. Take the address from `/tools` or `/plugins.json`: `id` finds the file, and `name` is only there to read. `Range` requests work. A file is up to 128 MB.

### `GET /api/v1/plugins.json` (1.3)

The plugins among the tools' files, as a plugin repository. NfoForge reads this format: a member adds this address and a read-only token there ([Tools](../../using/modules/tools.md#plugins)). `404 module_disabled` while the module is off.

```json
{
  "schema": 1,
  "name": "My Group",
  "plugins": [
    {
      "app": "nfoforge",
      "id": "example.titles",
      "name": "Titles",
      "summary": "Our title rules",
      "author": "ann",
      "homepage": "",
      "versions": [
        {
          "version": "1.2.0",
          "api": 3,
          "min_app": "2.1.0",
          "date": "2026-12-01",
          "changes": "Fixes the year in series titles.",
          "files": [
            {
              "url": "files/12/titles-1.2.0.zip",
              "sha256": "9f2c…",
              "size": 48213,
              "python": "3.13",
              "platform": "win_amd64"
            }
          ]
        }
      ]
    }
  ]
}
```

- A plugin is an uploaded ZIP with an `<app>-plugin.toml` at its top or in its only top folder. `app` is the start of that file's name, so other programs can use the same repository.
- `versions` are the published releases, newest first. `date` and `changes` are the release's date and changelog (Markdown).
- `url` is relative to this address and takes the same token.
- `python` and `platform` are there only for a compiled plugin.

### `GET /api/v1/releases/check` (1.3)

What a release would mean to the group, before it exists: the work its name stands for, by the group's own [matching rules](../../using/concepts.md), and who has claimed it. An uploader can ask this before an upload. Nothing is recorded.

| Parameter | Meaning |
| --- | --- |
| `name` | The release name, up to 512 characters. Required. |
| `media_type` | `movie` or `tv`. Required. |
| `tmdb_id` | The title's TMDB ID. Required. |

```json
{
  "media_type": "tv",
  "tmdb_id": 100,
  "title": "The Show",
  "problem": null,
  "problem_message": null,
  "season_number": 2,
  "variant_key": "res=1080p",
  "variant_label": "1080p",
  "claim": {
    "id": 41,
    "member": "ann",
    "mine": false,
    "created_at": "2026-11-20T10:00:00Z",
    "expires_at": "2026-12-20T10:00:00Z",
    "public_label": null
  },
  "releases": 0,
  "blocked": "taken",
  "blocked_message": "ann already claimed this.",
  "needs_confirmation": false,
  "unlisted_message": null
}
```

- `problem` is `null` when the name stands for a work the group claims. Otherwise it is release matching's reason code (`not_our_group`, `episode`, `missing_evidence`, …), `problem_message` says it for people, and the fields after them are empty.
- `claim` is the active claim on that work, or `null`; `mine` says whether it is the token's member's, and `public_label` (1.4) is its public label or `null`. `releases` counts the releases of that work the group already has.
- `blocked`, `blocked_message` and `needs_confirmation` say whether the member could claim it now, as in `GET /claims/check`. `unlisted_message` is set when TMDB doesn't list the season: claiming it then needs `confirm_unlisted`.
- To claim it, send `media_type`, `tmdb_id`, `season_number` and `variant_key` to `POST /api/v1/claims`.

### `GET /api/v1/requests`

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

## Writing (1.1)

These routes need a token with write access (`403 write_scope_required` otherwise); the `GET` ones work with any token. They run the same rules as the app: checklist permissions, limits, claim eligibility. A token acts as its member and only on their own claims: another member's claim is `404 not_found`, even for a manager. Checklist errors use the codes in the table above; claim errors keep the app's codes (for example `already_claimed`, `limit_reached`, `no_lifetime`, `not_active`).

### Checklists

| Route | Does |
| --- | --- |
| `GET /api/v1/lists` | The lists the member can open (own, shared, group), most recently changed first: `id`, `name`, `description`, `visibility` (`private`/`group`), `owner`, `updated_at`, `item_count`, `done_count`, `can_edit`, `can_manage`. |
| `GET /api/v1/lists/{id}` | The same, plus `items`: `{id, title, note, done}` in order. |
| `GET /api/v1/lists/{id}/export` | The list as a Markdown task list (`text/plain`). |
| `POST /api/v1/lists` | `{name, description?, visibility?}` creates a private list (`201`, the list). |
| `PATCH /api/v1/lists/{id}` | `{name?, description?}`; fields left out keep their value. Returns the list. |
| `POST /api/v1/lists/{id}/items` | `{items: [{title, note?, done?}]}` adds items (`201`, the new items). A list holds up to 10,000 items; titles up to 300 characters, notes 1000. |
| `PATCH /api/v1/lists/{id}/items/{item}` | `{title?, note?, done?}`. Returns the item. |
| `DELETE /api/v1/lists/{id}/items/{item}` | `204`. |

Deleting a list, its visibility and sharing are not in the API.

### Claims

| Route | Does |
| --- | --- |
| `GET /api/v1/claims/check` | Query: `media_type`, `tmdb_id`, `variant_key`, `season_number?`, repeated `qualifier=key=value`. Says whether the member could claim it now: `blocked` (a code or `null`), `blocked_message`, `needs_confirmation`, `owner`, `active_claims`, `claim_limit`, `season_listed`, … |
| `POST /api/v1/claims` | `{media_type, tmdb_id, season_number?, variant_key, qualifiers?, confirm?, confirm_unlisted?, notes?, public_label?}` (`public_label` from 1.4, up to 40 characters). `201` with the claim, in the shape of `GET /api/v1/claims`. |
| `POST /api/v1/claims/{id}/renew` | Restarts the claim's lifetime. Returns the claim. |
| `POST /api/v1/claims/{id}/cancel` | `{reason?}`. Returns the claim. |

## Versions

| Version | Core | Change |
| --- | --- | --- |
| 1.0 | 0.1.0 | First version. |
| 1.4 | unreleased | `public_label` on claims in `GET /claims`, `GET /titles/…` and `GET /releases/check`, and in `POST /claims`. |
| 1.3 | 0.5.0 | `GET /plugins.json`, `GET /files/{id}/{name}` and `GET /releases/check`; `files` in `GET /tools`. |
| 1.2 | unreleased | `include=attributes` on `GET /claims` adds each claim's `attributes` and `qualifiers`. |
| 1.1 | unreleased | Tokens have a scope. Write-scope tokens can change checklists and the member's own claims; `GET /lists` and `GET /claims/check` read them. |
