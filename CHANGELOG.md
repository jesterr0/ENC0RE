# Changelog

Enc0re's core follows [Semantic Versioning](https://semver.org/). The version lives in `core/Cargo.toml`; `enc0re --version` and `GET /api/version` report it, and a version tag `X.Y.Z` (a leading `v`, as in `vX.Y.Z`, is accepted too) publishes the image `ghcr.io/jesterr0/enc0re` as `X.Y.Z`, `X.Y` and `latest`. A pre-release tag (`X.Y.Z-dev.N`) publishes only `X.Y.Z-dev.N`. Each tag also gets a draft GitHub release with its notes from this file.

Extensions (release sources, completion consumers) depend on the contract versions, not on the core version. `GET /api/version` lists the contract versions this core supports. The reference adapter in `adapters/reference/` is versioned on its own.

What counts as a breaking change, from 1.0.0 on: removing or renaming an environment variable, CLI command or documented API field; dropping support for a contract version; a migration that cannot run from the previous minor release. Each needs a major version.

## [0.9.1] - 2027-01-01

### Security

- Updated `ammonia` to 4.2.9 (RUSTSEC-2026-0756, a crash on crafted `style` attributes). Enc0re was not exposed: raw HTML is off, so members can't write one.

## [0.9.0] - 2027-01-01

### Added

- **Staff see a red notice on every page when a release source stops working**: a failed job (a tracker refusing its API token, for example), an offline adapter, or an extension that is down. Before, only the overview showed it.
- **Manage and the Review tab show what is waiting**: red while a member has asked for a claim completion, grey for sightings that need review.

## [0.8.0] - 2026-12-30

### Added

- **Title pages list releases in a table**, best quality first: resolution, HDR, source, video, audio, cut, version and the trackers that have it. The releases page, search, the home page and phones show the same details on one line. `DV` and `DV HDR10` read differently, and a detail the name doesn't give is left blank. Claims and matching never use these details.
- **Every tracker's own name for a release**: hover over a tracker's badge, or open Names to copy one.

### Changed

- The releases page and the home page use the same tracker badges as search, so trackers without the release show dimmed. Custom CSS for the releases page's old `.badge` should use `.seen-badge`.

## [0.7.0] - 2026-12-30

Read the [upgrade notes](docs/operating/upgrading.md) first: existing duplicates merge only after one `enc0re reparse`.

### Changed

- **`DV HDR` releases count as Dolby Vision, never HDR10**, and no longer complete HDR10 claims. Open claims no longer change how a name is read. `DV HDR10+` completes only a claim on a variant for both; add one under Settings → Variants if your group makes them. The dynamic range preset now includes it.
- Tracker requests for `DV HDR` now mean Dolby Vision, not either.
- Release sources: a list such as `["dv", "hdr10"]` now reads as Dolby Vision. The payload format and contract version are unchanged.
- Changing the variant profile, or adding a cut, also matches recorded releases again when their name now reads as another variant.

### Fixed

- **The same release on several trackers shows once**, even when each tracker words its name differently.
- Renaming an item on a tracker no longer leaves the old release behind.
- Searching releases finds the name used by any tracker.
- Names ending in `x264 - GRP` or `-GRP.mkv [site]` are recognised as the group's.
- A title with accents is recognised when the release name leaves them out.

## [0.6.1] - 2026-12-28

### Changed

- Claims show the time as well as the date: when they were made, edited, renewed and closed, and when they expire. This covers title pages, My claims and claim history.

### Fixed

- **Editing a claim after its release is out now completes it.** A claim made with the wrong variant or season stayed open when it was corrected after the release had been recorded. The worker now matches such a release again on its next pass, which also completes claims already stuck this way. Releases published before the claim was made still don't complete it.
- The missing space in a claim's history on title pages ("createdby").

## [0.6.0] - 2026-12-26

### Security

- Updated the `ammonia` crate, which cleans the HTML made from members' Markdown, from 4.2.6 to 4.2.7 for RUSTSEC-2026-0716. Enc0re allows neither of the tags the flaw needs (`math` and `set`), so it was not exposed.

### Added

- **A public label on claims.** Each claim can carry up to 40 characters of free text that every member sees, such as `REPACK`. It never affects which release completes the claim. The owner and managers can edit it.
- **Read API 1.4:** `public_label` on claims in `GET /claims`, `GET /titles/…` and `GET /releases/check`, and accepted by `POST /claims`.
- **Completion consumer contract 2.1:** `claim.public_label` in every event about a claim. Consumers written for 2.0 keep working.
- Movies on My claims and in claim history show their year, and titles on My claims link to the title page.

### Changed

- **A smoother claim form for series.** Confirming a season TMDB doesn't list is now a checkbox beside the Claim button instead of a box that pushes the form around. Changing the season keeps the rows, labels and notes already filled in. "Another season number…" starts at the next number.

## [0.5.1] - 2026-12-22

A script that reads `version` from `GET /api/version` without signing in needs a change before this update: use `enc0re --version` on the server instead. The contract versions are still there.

### Security

- Updated the `zip` crate, which reads plugin ZIPs uploaded to the Tools page, from 6.0.0 to 9.7.3 for its published security advisories. Most concern extracting archives, which Enc0re does not do.

### Changed

- **`GET /api/version` lists only `contracts` to anyone signed out.** Signed-in members still get the name, version, build and event types too.
- `/third-party-licenses.txt` no longer names Enc0re.
- The sign-in, invite and password reset pages no longer show the footer with Enc0re's name and version. Signed-in members still see it.
- Updated the `rand`, `hmac` and `sha1` crates behind tokens and two-factor login. Existing tokens, authenticator apps and recovery codes keep working.

## [0.5.0] - 2026-12-22

A reverse proxy that limits uploads needs a higher limit for the new files on the Tools page: `client_max_body_size 130m;` in nginx.

### Added

- **Files on the Tools page.** Managers upload files with a release, up to 128 MB each, and members download them there. They need a login or a member's token. They are kept in the media volume, so backups include them.
- **The site as a plugin repository.** An uploaded ZIP that holds an app's plugin, such as `nfoforge-plugin.toml`, is also offered in that app: members add the site's address with their own read-only token, then install and update from inside it. Revoking the token or deactivating the member ends that ([Tools](docs/using/modules/tools.md#plugins)).
- **Read API 1.3**: `GET /api/v1/plugins.json`, `GET /api/v1/files/{id}/{name}`, `files` in `GET /api/v1/tools`, and `GET /api/v1/releases/check`, which says what work a release name stands for and who has claimed it.

### Changed

- When documentation is enabled, open it from **Account menu → User Guide & Docs**. This replaces the standalone **Docs** link in the top bar and mobile navigation. Its toggle has been removed from **Settings → Navigation**.

### Fixed

- Page not scrolling to token element when creating tokens.
- **Browse** prompts you to start the worker when the catalog is waiting for its first sync and no worker has checked in.

## [0.4.0] - 2026-12-19

### Changed

- **The core is one Rust binary.** Web server, worker and every operator command, with the same API, pages and database. Lower memory (about 10 MiB idle against 139 MiB) and faster search, browse and claim checks; `core/PORTING.md` has the measurements. The image no longer contains Python.
- **Browse is faster on deep pages** when many claims share a variant: the database now keeps statistics on how claims and releases name their season, and plans the "needs" filter accordingly (a page 20 levels deep: 78 ms to 14 ms).
- **Moving an install needs one step**: upgrade to 0.3.5 first, then run `enc0re adopt-database` once ([upgrading](docs/operating/upgrading.md#upgrading-enc0re)). `enc0re migrate`, `web` and `worker` refuse a Python core's database until then.
- **Completion consumer contract 2.0: consumers poll.** A consumer is its own process: an admin adds it under **Releases → Deliveries**, which gives it a token, and it asks the core for its events and acknowledges each one. Event payloads are unchanged. Contract 1.x (a Python function the worker called in process) is no longer supported: it is dropped without the deprecation period, which binds from 1.0.0 ([compatibility](docs/reference/contracts/extensions.md#deprecation-policy)). A consumer registered by 0.3 keeps its event types and waiting events; give it a token with **New token**.
- **The web server listens on port 8417**, not 8080, which other software often holds. Inside Compose, point consumers, sources and container proxies at `http://web:8417` (or `<project>-web-1:8417`). A host proxy is unaffected when `.env` sets `ENC0RE_PORT` (it picks the host side); with the default, point it at `127.0.0.1:8417`, or set `ENC0RE_PORT=127.0.0.1:8080` to keep the old address. `enc0re web --port` and `enc0re health --port` override it.
- `ops.points_report` always sends `minimum` as a number with a decimal point (`5.0`), as the contract documents; it repeated the stored setting (`5`) before.

### Removed

- **Extensions loaded into the core**: the `enc0re.extensions` entry point group (registration 1.0), `ENC0RE_EXTENSIONS`, `enc0re check` and `enc0re extensions`. Release sources were already separate processes; run consumers the same way. An image derived from Enc0re's to install extensions can't be built on 0.4.
- The adapter test kit's `check_registration`, `installed_registration` and `Adapter.extension_id`.

### Added

- **Completion consumers report their own health and logs**, as release sources do: `POST /api/consumer/v2/status` (shown under the consumer's label on **Settings → Overview**) and `POST /api/consumer/v2/logs` (under its ID on **Settings → Logs**), with the same bodies and limits. The test kit's `FakeConsumerCore` takes both. API: `kind` (`source` or `consumer`) on `GET /api/settings/overview/extension-status`.
- `enc0re health`: the Compose health check for `web`, without Python in the image.
- `/app/rust-third-party-licenses.html` in the image: the licenses of every crate in the binary.

## [0.3.5] - 2026-12-17

### Added

- **Complete a claim from the claims page.** Staff get **Complete…** on each claim under **Claims → Everyone**, with a reason that goes into the claim's history: the member earns the contribution points and is notified, as when a matched release completes it. For a release you verified yourself, such as one published before the member claimed it (which matching records but never completes). It follows **Manual completion** in Settings → Releases, like the review queue: Admins always, Managers when allowed.
- **Last seen on the members list.** **Members** shows when each member last used the site or one of their API tokens, next to their last sign-in, and can sort by it; the "not in 30/90/180 days" filter now goes by last seen rather than last sign-in. It is written with the session's and token's existing 5-minute touch, so it costs no extra writes per request. On upgrade it starts from live sessions, token use and the last sign-in. API: `last_seen_at` on `GET /api/members`.

## [0.3.4] - 2026-12-16

### Added

- **Act on many review items at once.** **Releases → Review** filters by reason (with a count for each) as well as source, status and name, and **Act on all…** applies one action to everything the filters select: **Dismiss all** (with one note), **Match all again**, or **Resolve all** to a variant, for old releases whose names never said their resolution or dynamic range. It shows how many sightings the action touches before you confirm and refuses if that changed meanwhile; sightings that completed a claim are never touched. Each run is one activity log entry. API: `POST /api/sightings/bulk` (`dry_run`, then `expected`), `reason` on `GET /api/sightings` and the `reasons` counts it returns.
- **Names without a group tag** (Settings → Releases → Release matching): **Send to review** (the default, as before) or **Ignore**, for a group that always tags its releases. A tracker full of untagged uploads from other people no longer fills the review queue. Changing it matches what waits in review, and what was ignored, again. API: `untagged` on `GET` and `PATCH /api/group`.
- **Completion consumer contract 1.2: `ops.review_summary`.** When more than 5 sightings go to review at once, staff get one summary (counts by reason and source, a few examples) instead of an `ops.claim_review` each. A consumer names it with `"contract": "1.2"`; one that doesn't hears nothing about such a burst. The adapter test kit knows the new event.
- **Read API 1.2: a claim's attributes, on request.** `GET /api/v1/claims?include=attributes` adds `attributes` and `qualifiers` to each claim (key, label, value and value label, e.g. Dynamic range: HDR10, Extra: IMAX), so a client no longer parses `variant_key`. Without `include` the answer is unchanged.

### Fixed

- **Review alerts no longer repeat.** `ops.claim_review` went out every time a sighting was matched again and stayed in review, so saving the variant profile re-announced the whole review queue (one group's staff room got about 700 messages before the chat server rate-limited the bot). Alerts now go out once per sighting and reason, after release matching has caught up; a re-match that leaves a sighting in review for the same reason is quiet. Sightings already in review when you upgrade are not announced again.

## [0.3.3] - 2026-12-16

### Fixed

- Updated to support latest tmdb-service.

## [0.3.2] - 2026-12-16

### Added

- **Layered attribute values.** In Settings → Variants, a value can carry others of its attribute (Dolby Vision carries HDR10). A release whose evidence could be either (the name says HDR, the files say DV) no longer goes to review: it matches the variant a release of that name was already recorded with, else the one exactly one active claim waits for, else the carried value. The dynamic range preset has HDR10+ and Dolby Vision carrying HDR10; existing profiles set it once under **Layers**.
- **Resolve in review.** Sightings matching couldn't place have a **Resolve…** action: pick the variant (with any cut or extra), the title, or the season. The sighting is confirmed and matched again at once, completing an active claim that fits, and the answer is kept through re-matches and profile changes until the source changes the item. **Clear resolution** undoes it. Claim history says "resolved by" the manager (`POST` and `DELETE /api/sightings/{id}/resolve`).

### Changed

- Handled TCP keepalives from TMDB-Service (in the event it goes down or gets an update during the TMDB task).

## [0.3.1] - 2026-12-12

### Changed

- **Bigger checklists.** A checklist holds up to 10,000 items (was 1,000) and its description up to 2,000 characters (was 500). Long lists scroll smoothly: only the visible items are drawn.

### Added

- **Forgot your password? on the sign-in page.** A member enters their username and the request goes to the Admins (nothing is emailed). Admins see a count on **Members** in the header and a **Password reset requests** list on **Manage → Members**, where they issue the one-time link or dismiss the request. The page answers the same for any username, and each address can send 5 requests an hour. API: `POST /api/auth/reset-request`, `DELETE /api/members/{id}/reset-request`, `reset_requested_at` on members and `reset_requests` on the session (Admins).
- **Search and filter members.** **Manage → Members** has a search box (username, and email for admins), filters for role, label, no recent sign-in (30, 90 or 180 days) and two-factor required but off, a **Hide deactivated** option, and an order: username, recent sign-in, most active claims or newest members.
- **Filter and sort claims.** **My claims** and **Everyone** have a search box (title, and member on Everyone), a Movies/Seasons filter, and an order: soonest expiry, newest, oldest or title. **History** gains the same search and type filter, and orders by newest, oldest, recently closed or title; the API takes `q`, `media_type` and `sort` on `GET /api/claims/history`.
- **Contribution adjustment types.** A manager's adjustment can be marked Bonus, Correction, Carry-over or Other, and the member's entry list shows that instead of "Adjustment". Adjustments in the app can now be up to ±100,000 points (was ±1,000), the same as the import.
- **Search within a checklist.** Find items by title or note; it works together with the All, To do and Done filter.
- **Read API 1.1: checklists and claims for your own tools.** Personal API tokens now have an access level, chosen when you create one on **Account → API tokens**. Existing tokens stay read-only. A read-and-write token can create and edit checklists and their items, and claim, renew and cancel the member's own claims, under the same rules as the app; any token can read lists and check whether a work can be claimed. See the [read API contract](docs/reference/contracts/read-api.md).

### Fixed

- **The New checklist form is as wide as the rest of the page.** It was a narrow card pushed to the left.
- Moderation tab text could overflow on mobile.

## [0.3.0] - 2026-12-11

### Added

- **Where a release was seen, in search and on title pages.** Each search result lists the title's newest releases with one badge per source (lit when the source has it, dim when it doesn't, struck through when withdrawn), and a title's Releases section shows the same badges. `GET /api/search` takes `with_releases=true` for this, and title history releases carry `seen_on`.
- **Log viewer.** Admins can read the warnings and errors of the web server and the worker under **Settings → Logs**, with tracebacks, filters, and links from the Overview. Entries are stored in the database with secrets removed, repeats are collapsed, and old ones are removed after 14 days or 50,000 entries (both adjustable). `ENC0RE_LOG_DB_LEVEL` sets the lowest level stored. Container output is unchanged. Extensions can send their own warnings and errors to `POST /api/ingest/v1/logs` (the testkit's fake core accepts it).
- **Date and time preferences.** In **Account → Date and time**, members can search for a time zone, choose a date format, and preview both before saving. Preferences follow the member across devices. By default, timestamps follow the device’s time zone and dates use the browser’s regional format. Date-only values, such as release dates, keep their original calendar day.
- **Operator events and extension status.** Completion consumers (contract 1.1) can receive `ops.error` (a worker task started failing), `ops.claim_review` (a sighting waits for a person) and a weekly `ops.points_report`, for a staff chat room or similar. Admins schedule the report under Contribution settings. Extensions report their own health (an IRC bot, a poller) to `POST /api/ingest/v1/status`, and managers see it on Settings → Overview.
- **The built-in guide no longer shifts while it loads.** It used web fonts from Google Fonts, so the text repainted when they arrived; it now uses system fonts and makes no outside request. The theme's own files are kept by the browser instead of being checked on every page.

### Security
- Completion delivery and consumer status expose safe error summaries. Detailed extension errors stay in worker logs.
- Session renewal keeps a fixed idle window. Staff membership and access-link changes recheck the current session. Account recovery revokes personal tokens, and two-factor enrollment rotates the retained session cookie.
- Backup restore instructions invalidate restored credentials and require checking changes to member access before reopening the site.
- Password resets invalidate pending two-factor challenges. Personal API tokens respect required two-factor enrollment, and credential changes recheck the initiating browser session before writing. Two-factor settings limit failed code attempts per account.
- Adapter writes recheck source authorization under a transaction lock. Automatic matching respects source disablement and trust changes, and material edits to unfinished sightings clear prior manager approval. Review actions reject withdrawn sightings and sightings that changed after they were opened, and automatic completion rechecks the claim’s work under lock. Claim history preserves the URL and publication time recorded at completion.
- HTTP request bodies, variant matching, and each member’s hidden suggestions are bounded. Catalog status keeps database diagnostics out of member-facing responses.
- Personal stylesheets require the owner's session. Avatar replacement reclaims unreferenced files after the database commit. After sign-in, redirects stay on the site, and the reference adapter rejects redirects from its configured ingest endpoint.
- Compose publishes the web port on loopback by default. Existing deployments using a host reverse proxy should set `ENC0RE_PORT=127.0.0.1:8080` in their `.env`.
- Static guides serve files only from the configured guide directory. The docs verification job runs with read-only permissions. Bundled catalog initialization safely quotes the reader password and database identifiers.
- Routing error page.
- Controls for members to requets claim completion by admins (or managers if enabled).

### Changed

- In /members the password reset links are now generated in-line.
- **Mobile navigation and stats.** Settings and Releases use a section dropdown on phones. Stats keeps totals, monthly figures, and sortable member figures readable without horizontal scrolling.

### Fixed

- Remove green border from request panel on home page.
- TMDB logo very large on some page loads for a second.
- **Mobile layout and claims.** Page spacing is more consistent on narrow screens. The claim dialog fits within the viewport and scrolls to keep every field and action reachable.
- Title search, Title details, and Contribution was not at the same width as the rest of the pages.
- Edge case where you could load a stale frontend window.

## [0.2.3] - 2026-12-10

### Added
- **Docs in the header.** When the guide is served (`ENC0RE_DOCS_PATH`), the header and the phone menu link to it as **Docs**. Managers can hide it from members in **Settings → Navigation**; the account menu's **User guide** stays.

### Fixed
- A new tab no longer shows Enc0re's icon and name for a moment before the group's. The page links the new `/api/branding/favicon`, which redirects to the uploaded favicon, and the tab title is the site name from the browser's last visit until branding loads.
- **Account** is now as wide as every other page.

## [0.2.2] - 2026-12-10

### Added
- **A members-only guide.** `ENC0RE_DOCS_ACCESS=members` keeps the guide at `ENC0RE_DOCS_PATH` to signed-in members: anyone else is sent to sign in and brought back to the page they asked for. `ENC0RE_DOCS_DIR` can point at your group's own static guide (MkDocs, Zensical) to serve it instead of this one ([serving the user guide](docs/operating/installation.md#serving-the-user-guide)). The default, `public`, changes nothing.

## [0.2.1] - 2026-12-10

### Added
- **Seasonal snow.** **Settings → Themes and CSS → Seasonal effects** turns on falling snow on every page, the sign-in page included: always, or automatically from December 1 to January 1. Members can turn it off on **Account**, and it never shows when a device asks for reduced motion. Themes can recolour it with `--snow-color` ([theming](docs/operating/theming.md#snow-colour)).
- **The user guide on your own site.** The image now includes this guide. Set `ENC0RE_DOCS_PATH` (for example `/docs`) to serve it there; the account menu then links to it. Off unless set ([serving the user guide](docs/operating/installation.md#serving-the-user-guide)).
- **List progress.** Lists show a progress bar on their card and page. **All**, **To do** and **Done**, with counts, replace the item filter menu.
- **Posters on claims.** **My claims**, **All claims**, **History** and the home page's status and activity show each claim's TMDB poster (a season shows its series'), or a placeholder when TMDB has none. Claims in the API carry `poster_path`.
- **Sign-in background.** **Settings → Branding** takes a picture (up to 4 MB) for behind the sign-in page and invite and reset links, with a scrim and panel that keep the form readable in light and dark ([theming](docs/operating/theming.md#sign-in-background)).

### Changed
- An open list shows other members' changes within about 3 seconds (was 15), and the Lists page keeps its progress current. Checks answer "not modified" when nothing changed, so they cost the server almost nothing, and stop while the tab is hidden.
- **Days until a claim expires** (was "Claim lifetime (days)") and **Reminder, days before expiry** (was "Remind before expiry (days)") in **Settings**.

### Fixed
- Emptying **Days until a claim expires** now drops the deadline of every active claim. Before, those claims still expired on their old date, and their **Renew** button failed. A shorter or longer lifetime still leaves existing deadlines alone until the claim is renewed ([group settings](docs/using/managers/settings.md#changing-how-long-claims-last)).

## [0.2.0] - 2026-12-10

### Added
- **Moving from another site.** `enc0re import-members FILE` creates accounts from a CSV (username, contact email, role, join date); imported accounts get a password nobody knows, and an Admin sends each a password reset link from **Members**. `enc0re import-contribution FILE` adds contribution entries with their original dates (member, points, earned at, reason). Both check the whole file before writing anything, skip rows imported before, and take `--dry-run` ([command line reference](docs/reference/cli.md#moving-from-another-site)).
- **Backdated adjustments.** A manager's contribution adjustment can be dated in the past (**Earned on**). It falls off at that date plus the window, so one older than the window counts toward all-time points only.

## [0.1.0] - 2026-12-09

First release.

### Catalog and claims
- A local copy of TMDB-Service's movies, series, seasons and episode groups, refreshed on a schedule. The bundled TMDB-Service (`bundled-catalog` profile) defaults to 1.5.0 (`TMDB_SERVICE_VERSION`).
- Claims per title and variant: variant profiles, claim limits, lifetimes and renewals, the existing-release rule and history. Seasons TMDB doesn't list can be claimed after confirming them (decision 0002).
- Variant qualifiers (decision 0003): cuts and extras such as "2160p · Director's Cut", claimed, matched and completed separately from the base variant. Members can add a cut or extra that isn't listed (decision 0006); it is matched in release names like a listed one.
- Claim notices in the owner's inbox: before a claim expires (`claims.reminder_days` ahead), when it expires, and when staff change it.
- Browse with posters and per-season state, Suggestions, and title pages with details, IDs, history, TMDB's other season orders, blocks, requests and forum topics.
- Title search in the header and at `/search`: ignores case, accents, punctuation and spaces, matches original titles in any script, narrows by year, and opens a title from a TMDB link, `tmdb:ID`, `tv/ID` or an IMDb ID.
- Blocked titles: managers block new claims on a title or season, with a reason members see.
- Suggestion removal requests: members ask staff to remove a movie from Suggestions; staff decide in the Inbox and can restore it in **Settings → Moderation**.
- Lists: private or group checklists with per-member view and edit grants and Markdown export.

### Release automation
- Release sources over HTTP (`docs/reference/contracts/release-source.md`, contract 1.0): sightings, checkpoints, withdrawals and tracker requests. Each source is **trusted**, **review** or **observe only**.
- Matching with the default parser, operator review, confirming sightings, and re-matching (`enc0re reparse`).
- Completion consumers (`docs/reference/contracts/completion-event.md`, contract 1.0) with at-least-once delivery: `claim.completed`, `claim.created`, `claim.canceled`, `claim.expired`, `claim.renewed`, `tool.released`, `forum.topic_published` and `request.opened`, opt-in per consumer.
- **Releases** (seen and not seen on each source, qualifier filters), **Requests**, and **Stats** for releases and completions.
- **Settings → Jobs** shows each source's jobs, schedules and heartbeats, with **Run now**. **Overview** shows review queues, worker and catalog status, delivery failures and source activity.
- Extensions register through the `enc0re.extensions` entry point and `ENC0RE_EXTENSIONS`; `enc0re extensions` and `enc0re check` show and verify them. The adapter test kit (`adapters/testkit/`) checks release sources and consumers.

### Members
- Invites, roles (Admin, Manager, member), password resets, avatars, member labels and a manager activity log. Members change their password and contact email on **Account**.
- Two-factor login (TOTP and recovery codes), optionally required for managers or everyone.
- Personal API tokens and the read API (`docs/reference/contracts/read-api.md`, 1.0): `/me`, `/claims`, `/titles`, `/releases`, `/tools` and `/requests`.
- Contribution module (decision 0004), Tools module and Forum module, each off by default.
- A home page: News, my status, open requests, recent releases and claims, and suggestions.
- Branding, themes, site and personal CSS (`docs/operating/theming.md`); managers choose which header links members see.

### Installation and security
- Docker Compose install, catalog setups, HTTPS, upgrading and backups (`docs/operating/installation.md`); every setting in `docs/operating/configuration.md`; extensions in `docs/extensions/`. Documentation site built with Zensical.
- Images published to `ghcr.io/jesterr0/enc0re` on version tags. `enc0re web` and `enc0re worker` check extensions and apply migrations before starting.
- Failed logins limited per client address; security headers on every response; API responses not cached.
- MIT `LICENSE` and `THIRD_PARTY_NOTICES.md`, both in the image under `/app/`; the frontend serves `/third-party-licenses.txt`.
