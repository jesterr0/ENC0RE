# Changelog

Enc0re's core follows [Semantic Versioning](https://semver.org/). The version lives in `backend/pyproject.toml`; `enc0re --version` and `GET /api/version` report it, and a `vX.Y.Z` tag publishes the image `ghcr.io/jesterr0/enc0re` as `X.Y.Z`, `X.Y` and `latest`. A pre-release tag (`vX.Y.Z-dev.N`) publishes only `X.Y.Z-dev.N`; `enc0re --version` shows it as Python spells it (`X.Y.Z.devN`).

Extensions (release sources, completion consumers) depend on the contract versions, not on the core version. `GET /api/version` lists the contract versions this core supports. The reference adapter in `adapters/reference/` is versioned on its own.

What counts as a breaking change, from 1.0.0 on: removing or renaming an environment variable, CLI command, entry-point group or documented API field; dropping support for a contract version; a migration that cannot run from the previous minor release. Each needs a major version.

## [Unreleased]

### Added
- Claim lifecycle events for consumers (completion consumer contract 1.1): `claim.created`, `claim.canceled`, `claim.expired` and `claim.renewed`, written in the same transaction as the change. A consumer receives them only if its registration lists them under `events`; 1.0 consumers keep receiving `claim.completed` only. Every event's `claim` gains `expires_at`. `GET /api/version` lists contract 1.1 and the new event types. **Releases → Deliveries** shows each delivery's event type. The adapter test kit validates `events`, builds samples of each type (`sample_event(event_type=...)`) and checks a consumer against the types it names.
- Migration `0003` adds `consumer_subscription`; existing consumers keep their `claim.completed` stream from when they were first seen.
- Personal API tokens and read API 1.0 (`docs/contracts/read-api.md`) for members' own tools. **Account → API tokens**: a member creates up to 5 named tokens (`pt_…`, shown once, only the SHA-256 stored), sees when each was created and last used, and revokes them. **Members** shows each member's token count; managers see the names and dates and can revoke. Deactivating a member revokes all of their tokens. Tokens are read-only, sent as `Authorization: Bearer pt_…`, and accepted only under `/api/v1/`; that API never accepts the session cookie. Endpoints: `GET /api/v1/me` (the "is this an active member" check), `GET /api/v1/claims` (the token owner's claims, filtered by state, paginated), `GET /api/v1/titles/{media_type}/{tmdb_id}` (seasons and each variant's state with its active claim). Wrong tokens count toward the failed-login limit per address. `GET /api/version` lists `read_api` 1.0.
- Migration `0004` adds `api_token`.
- Source modes: a release source is **trusted** (completes claims), **review** (each release waits for a manager; was "untrusted") or **observe only** (records releases, which count as existing releases, but never completes a claim and never fills the review queue; what can't be matched is kept as ignored with its reason). Picked under **Releases → Sources**, which also links to a source's ignored sightings. Release source contract 1.1: `GET /api/ingest/v1/source` adds `mode`; `trusted` stays. New reason code `observed_only`.
- **Releases** for every member: the group's recorded releases, newest first, with a badge per source each was seen on (linking to the tracker page), search by title or release name, and filters by type, variant, **seen on** and **not seen on** a source (the "on X but not on Y yet" view). Filters are in the URL. Read API 1.1 adds the same list as `GET /api/v1/releases`.
- Migration `0005` replaces `release_source.trusted` with `mode` (`true` → `trusted`, `false` → `review`).
- Contribution module (decision 0004), off by default: **Settings → Contribution** turns it on (optionally giving points for past completions), sets the window points count for (42 days), a minimum, warning and grace days, and point rules (first match wins, per movie or per episode, matched on variant values; the last rule is the default). Completing a claim, by a source or by hand, earns its entry in the same transaction, once. A season without an episode count in the catalog waits for a manager to set its points. **Contribution** page: a member's active and all-time points, status (on track, at risk, below, new), entries with the date each falls off, and what active claims would earn; managers see every member sorted by status and can add adjustments, set an entry's points and revalue a member under the current rules. A member who becomes at risk or below sees one notice under the header until they dismiss it. Read API 1.3: `GET /api/v1/me` adds `contribution`. Migration `0006` adds `contribution_entry` and `contribution_standing`.
- Variant qualifiers (decision 0003): cuts and extras outside the 64-variant cap. **Settings → Release variants → Qualifiers**: a manager adds the preset **Cut** list (guessit's editions) or **Extra** list (IMAX, Open Matte, Remastered, Restored), or their own, and edits each value's label, key and release-name aliases. The claim dialog adds optional dropdowns ("Cut: None"); "2160p · Director's Cut" is claimed, matched and completed separately from "2160p". The parser reads cuts from the profile's list; a release with no cut token has none; two cuts in one name go to review. The title page lists qualified claims and releases under their base variant. `GET /api/qualifiers` lists them for members; `POST /api/claims` takes `qualifiers`, `GET /api/claims/check` takes repeated `qualifier=key=value`. Release source contract 1.2 adds evidence `extra`. Read API 1.2: `/titles` lists qualified variants that have a claim or release; the `/releases` variant filter also finds a variant's qualified releases. Profiles stored before this have no qualifiers and keep every key.
- Member labels: **Settings → Member labels** defines up to 32 labels (name, colour, an optional icon from a fixed list, "colours the name", "members see it", order); **Members** assigns up to 8 per member and shows who added each and when. Labels show wherever a username does: the icons after the name, and the first label that colours names colours it. Members, Account and Contribution show them as chips. Labels hidden from members show only to managers. They never grant access. `GET /api/labels` (definitions and username → labels, filtered to what the caller may see), `POST`/`PATCH`/`DELETE /api/labels`, `PUT /api/labels/order`, `PUT /api/members/{id}/labels`; `GET /api/members` returns each member's `labels`. Read API 1.4: `GET /api/v1/me` adds `labels` (visible ones only). Custom CSS hooks `.member-name[data-labels]`, `.member-name-icon`, `.member-label[data-label]`. Migration `0007` adds `member_label` and `member_label_assignment`.
- Contribution minimums per member label: while contribution is tracked, **Settings → Member labels** gives a label a minimum or makes it exempt. A member's minimum is the lowest among their labels, else the site-wide one (a label's minimum applies even when the site sets none); a member with an exempt label is always on track and gets no notice, and still earns points. The Contribution members table has a **Minimum** column ("Exempt" for exempt members), and a member's detail compares their points with their own minimum. `GET /api/contribution/members` and `…/members/{id}` return each member's `minimum` and `exempt`.
- Blocked titles: a manager blocks new claims on a title or one season of a series, with a reason members see (**Block claims…** on the title page; **Settings → Blocked titles** lists, edits and lifts blocks). A blocked unit can't be claimed (`title_blocked`, checked before every other rule), is left out of Suggestions and Browse's "needs" view, and shows a **Blocked** badge in Browse's full view and on the title page. Active claims stay and can renew and complete; releases are still recorded. `GET`/`PUT /api/blocks`, `DELETE /api/blocks/{id}`; the title page's history and Browse items return the blocks. Read API 1.5: `GET /api/v1/titles/{media_type}/{tmdb_id}` adds `blocks`. Custom CSS hooks `.title-blocks`, `.title-blocked-badge`, `.title-blocked`, `.block-dialog`. Migration `0008` adds `title_block`.

### Changed
- The managers' review queue moved from `/releases` to `/releases/review` (old links with `?source=` or `?status=` redirect there). The browser API's sources and sightings return `mode` / `source_mode` instead of `trusted` (sources keep `trusted` as a derived field); creating or changing a source takes `mode`.
- A batch's response from `POST /api/ingest/v1/sightings` carries the batch's own `contract` version, so a 1.0 adapter still gets `"1.0"`.
- Applying a variant profile sends sightings in review and ignored sightings back to matching, as changing the group tags does.
- The members' release list filter by variant also finds that variant's qualified releases.
- **Releases** has a filter per qualifier (Cut, Extra): Any, None (releases without one) or a value. `GET /api/releases` takes repeated `qualifier=key=value` (`key=` for none) and returns the profile's `qualifiers` for the dropdowns.

### Fixed
- Members: the table's headers sat one column off after the API tokens column was added; it now has its own "API tokens" header.
- The worker no longer stalls when TMDB-Service's database is unreachable: the catalog connection gives up after 10 seconds per address, so matching, expiry and event delivery keep running. Before, a refresh could hang the whole worker loop.
- Contribution page: picking a member scrolls to their details instead of jumping to the top of the page; the members list and your own totals update after a manager sets points, adds an adjustment or revalues; the set-points form names the claim instead of an entry number; missing spaces in "5 / 10" and "“reason” by name".
- Settings → Contribution: the minimum field lines up with its neighbours, and every point rule's columns line up with the default rule's.
- My claims: a space before "Find something to claim."

## [0.1.0] - 2026-12-03

First release. Everything in 0.1.0-dev.1, 0.1.0-dev.2 and the 0.1.0 baseline below, plus:

### Security
- Failed logins are limited per client address: after 10 in 15 minutes, `POST /api/auth/login` answers 429 with `Retry-After` (before checking the password) until the oldest leaves the window; a successful login clears the count. The web log notes each address that reaches the limit. Behind a reverse proxy, `ENC0RE_FORWARDED_ALLOW_IPS` must trust it (docs/install.md, step 5).
- Every response carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY` and `Content-Security-Policy: frame-ancestors 'none'` (no framing by other sites), `Referrer-Policy: same-origin` (invite and reset tokens never leave the site in a referrer) and a `Permissions-Policy`; API responses are `Cache-Control: no-store`. Headers a route sets itself (media files) are kept.

### Changed
- The bundled TMDB-Service (`bundled-catalog` profile) defaults to 1.5.0 (`TMDB_SERVICE_VERSION`), which stores TMDB's episode groups for the title page's "Other season orders on TMDB". A shared TMDB-Service on 1.4.0 still works; that list stays empty.

### Added
- MIT `LICENSE` and `THIRD_PARTY_NOTICES.md` (Python packages in the image, bundled npm packages, uv, the base image, TMDB's logo and data); both are copied into the image under `/app/`. The frontend build writes `third-party-licenses.txt` (full license texts of every bundled npm package), served at `/third-party-licenses.txt`. The core, the reference adapter and the test kit declare `license = "MIT"`.

## [0.1.0-dev.2] - 2026-12-03

First published image, for trying an installation before 0.1.0. The same code as 0.1.0-dev.1, whose CI run failed before publishing (two CI-only bugs, fixed here).

## [0.1.0-dev.1] - 2026-12-03

First pre-release tag; never published as an image. Everything under "0.1.0 baseline" below is included.

### Added
- `web` has a Compose healthcheck (`GET /api/version`), so services in the same project (a release source) can wait for it.
- The image has a writable `/data/ext` for extensions' own files (mount a volume there; `docs/extensions.md`).
- TMDB episode groups on the title page (decision 0002): "Other season orders on TMDB" lists each group of the series with its parts and episode ranges; picking a part fills that season number into "Claim another season". The catalog refresh copies them into `catalog_episode_group_part` (migration 0002) from TMDB-Service's `series_episode_groups` and `series_episode_group_parts`, and leaves it empty when TMDB-Service doesn't have those tables. Title history has `episode_groups`.
- Seasons TMDB doesn't list (decision 0002): members can claim any season number from 0 to 9999 after confirming it (`POST /api/claims` refuses with `season_not_listed` unless `confirm_unlisted` is set; `GET /api/claims/check` reports `season_listed`, `listed_seasons` and `unlisted_message`). Browse, Suggestions and the title page show a season that has a claim (any state) or a release even when TMDB doesn't list it, marked `listed: false`; title history `seasons` are now objects with name, episode count, air date and `listed`, plus `in_catalog`. The series itself must still be in the catalog.
- `enc0re --version` and a public `GET /api/version` with the core version, supported contract versions and event payload versions.
- Tag-triggered image publishing to GHCR in CI.
- Extension registration: one `enc0re.extensions` entry point per extension declares its ID, capabilities with contract versions, and settings. `ENC0RE_EXTENSIONS` enables them by ID. `enc0re extensions` lists them; `enc0re check` (run by the Docker entrypoint before migrating) refuses to start with a missing or incompatible one. Compatibility and deprecation policy in `docs/contracts/extensions.md`.
- Docs: `docs/install.md` (Compose install, catalog setups, HTTPS, upgrading), `docs/configuration.md` (every environment variable and instance setting, kept complete by a test), `docs/extensions.md` (writing, testing and installing extensions).
- Backups: `docs/install.md` "Backups" documents backing up the database (without the catalog copy) and the media volume, and restoring them into a new or the current installation. A test runs the documented commands.
- Upgrade check `scripts/upgrade_check.py` (CI job `upgrade`): installs an older core and this one from wheels, each with the reference adapter's wheel, creates a claim and settings on the old one, upgrades on the same database and media, and completes the claim once through the adapter.
- Adapter test kit `enc0re-adapter-testkit` (`adapters/testkit/`): a fake core and pytest checks for release sources (valid batches, checkpoints, replay, recovery after a failed request, refusals, registration) and completion consumers. CI runs it against the reference adapter.

### Changed
- `enc0re web` and `enc0re worker` check the enabled extensions and apply migrations before starting, with or without Docker (`--no-migrate` skips both). The Docker entrypoint no longer runs them separately.
- The development migrations 0001–0012 are squashed into one initial migration. A development database at 0012 is restamped automatically; older development databases must be recreated.
- Release source contract 1.0 and completion consumer contract 1.0 are stable (no longer drafts). The documents now match the code: `GET /source` fields, every field limit, batch-level errors, check order, matching reason codes, and the automatic `completion.reason` text.
- Ingest checks types strictly, as the contract always said: `published_at` must be a string (a Unix number was accepted), and TMDb/TVDB IDs, `season` and `episode` must be JSON integers (`"5"`, `5.0` and `true` were accepted).
- Completion consumers are now extensions: the `enc0re.consumers` entry point group and `ENC0RE_CONSUMERS` are replaced by the registration above; a consumer's name is its extension ID.
- Renamed to Enc0re: CLI and Python package `enc0re`, environment prefix `ENC0RE_` (the `CLAIMS_` names are gone), entry-point group `enc0re.consumers`, image `ghcr.io/jesterr0/enc0re`, reference adapter `enc0re-reference-adapter`.

## 0.1.0 baseline (never tagged)

What existed before milestone 4; the upgrade check started from it (development migration `0012`, commit `58e00da`).

- Catalog: a local copy of TMDB-Service's movies, series and seasons, refreshed on a schedule.
- Members: invites, roles, password resets, avatars.
- Claims: variant profiles, claim limits, lifetimes and renewals, the existing-release rule, history.
- Suggestions, Browse with posters, title pages.
- Release automation: release source contract 1.0 (HTTP), matching, operator review, confirming untrusted sightings, completion consumer contract 1.0 with at-least-once delivery.
- Branding, themes, site and personal CSS.
