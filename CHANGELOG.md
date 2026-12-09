# Changelog

Enc0re's core follows [Semantic Versioning](https://semver.org/). The version lives in `backend/pyproject.toml`; `enc0re --version` and `GET /api/version` report it, and a version tag `X.Y.Z` (a leading `v`, as in `vX.Y.Z`, is accepted too) publishes the image `ghcr.io/jesterr0/enc0re` as `X.Y.Z`, `X.Y` and `latest`. A pre-release tag (`X.Y.Z-dev.N`) publishes only `X.Y.Z-dev.N`; `enc0re --version` shows it as Python spells it (`X.Y.Z.devN`).

Extensions (release sources, completion consumers) depend on the contract versions, not on the core version. `GET /api/version` lists the contract versions this core supports. The reference adapter in `adapters/reference/` is versioned on its own.

What counts as a breaking change, from 1.0.0 on: removing or renaming an environment variable, CLI command, entry-point group or documented API field; dropping support for a contract version; a migration that cannot run from the previous minor release. Each needs a major version.

## [Unreleased]

- **Docs** are restructured and published: user guide (`docs/using/`), operations (`docs/operating/`), extension tutorials (`docs/extensions/`), reference contracts and decisions (`docs/reference/`). Built with Zensical and deployed to GitHub Pages on every push to `main`; pull requests get a build check.
- **Inbox** shows private notices and lets staff review requests to remove movies from Suggestions. Staff can restore approved removals in **Settings → Moderation**.
- **Claim notices** reach the owner's inbox when a claim is about to expire (once per deadline, `claims.reminder_days` ahead), when it expires, and when staff cancel, delete, extend, change or complete it by hand. Changes the member makes themselves send nothing.
- **Contracts** start at 1.0 for the first release: release source, completion consumer and read API each have one version, and every endpoint, field and event type is part of it.
- **Admin** controls staff access, instance settings, and source credentials. Managers keep day-to-day operations and forum category management. Existing installations select an Admin with `enc0re promote-admin NAME` after upgrading.
- **Browse** loads faster: it no longer counts every matching title in the catalog. Pages show "Page N" with Previous and Next; the number of results appears once you reach the last page.
- **Manage → Overview** shows review queues and their oldest items, worker and catalog status, delivery failures, and release-source activity.

## [0.1.0] - not yet tagged

First release.

### Catalog and claims
- A local copy of TMDB-Service's movies, series, seasons and episode groups, refreshed on a schedule. The bundled TMDB-Service (`bundled-catalog` profile) defaults to 1.5.0 (`TMDB_SERVICE_VERSION`).
- Claims per title and variant: variant profiles, claim limits, lifetimes and renewals, the existing-release rule and history. Seasons TMDB doesn't list can be claimed after confirming them (decision 0002).
- Variant qualifiers (decision 0003): cuts and extras such as "2160p · Director's Cut", claimed, matched and completed separately from the base variant.
- Custom cuts (decision 0006): the Cut and Extra cells on the claim form are combo boxes: type to filter the list, or type a cut that is not on it and add it. It is matched in release names like a listed cut, and everyone can pick it afterwards. Migration 0019 adds the table.
- Suggestions, Browse with posters, and title pages with history, TMDB's other season orders, blocks, requests and forum topics.
- Unclaimed, unreleased work carries no label on Browse, Suggestions or title pages, only a Claim button; claimed and released work still shows. A group's catalogue is only what it has recorded, so "nothing recorded" can't be told apart from "needs work". Browse's **Show** filter reads **Available** instead of **Needs work**, and the `.state-open` class is gone from the theming hooks.
- Browse and Suggestions cards are one shape: a series with several seasons gets a season picker (each season listed with its year and whether it is claimed or released) instead of a list that stretches the card, with the picked season's state and Claim button underneath. Cards in a row also share row heights through a CSS subgrid, so a long title or a wrapped "23 seasons · 2005–2026" line moves that row in every card beside it. Only a card's poster and title link to the title page; the rest of the card is for its controls, so clicking beside them no longer navigates away.
- A title that a card cuts off at two lines shows its full name in a tooltip on hover or keyboard focus. Short titles get none.
- A long season name in a card's picker is cut with an ellipsis instead of widening that card and its poster.
- Blocked titles: managers block new claims on a title or season, with a reason members see.
- Title search: a search box in the header suggests titles as you type (arrow keys and Enter, `/` to focus it), and `/search` lists up to 50 results with their claim state and a Claim button. It ignores case, accents, punctuation and spaces ("spiderman", "amelie", "fast and furious"), matches original titles in any script, ranks by how well a title matches and how popular it is, narrows by a trailing year ("Dune 2021"), and opens a title from a TMDB link, `tmdb:ID`, `tv/ID` or an IMDb ID. Needs the `pg_trgm` and `unaccent` extensions, which migration 0018 creates; the migration rewrites the catalog table once (about 25 seconds for 1.5 million titles).
- Title pages show the title with its year and a button that copies "Title (Year)", a details list (first and last air dates or release date, status, series type, language, countries, seasons, episodes, runtime, TMDB rating and votes, popularity), and the TMDB and IMDb IDs with copy buttons. The catalog now also copies `origin_country`, and for series `type` and `last_air_date`, from TMDB-Service.
- Hover hints everywhere (full dates behind "2 days ago", badges, icon buttons) use the site's tooltip instead of the browser's `title` popup, so they match the theme and appear sooner. Buttons and links show theirs on keyboard focus too.

### Release automation
- Release sources over HTTP (`docs/reference/contracts/release-source.md`, contract 1.0): sightings, checkpoints, withdrawals of deleted items, and tracker requests. Each source is **trusted**, **review** or **observe only**.
- Matching with the default parser 2, operator review, confirming sightings, and moving a release when re-matching corrects it (`enc0re reparse`).
- Completion consumers (`docs/reference/contracts/completion-event.md`, contract 1.0) with at-least-once delivery: `claim.completed`, `claim.created`, `claim.canceled`, `claim.expired`, `claim.renewed`, `tool.released`, `forum.topic_published` and `request.opened`, opt-in per consumer.
- **Releases** for every member (seen on / not seen on a source, qualifier filters), **Requests** with badges and a strip above Browse, and **Stats** for releases and completions.
- Extension registration through the `enc0re.extensions` entry point, `ENC0RE_EXTENSIONS`, `enc0re extensions` and `enc0re check`. The adapter test kit (`adapters/testkit/`) checks release sources and consumers; CI runs it against the reference adapter.

### Members
- Invites, roles, password resets, avatars, member labels (colours, icons, visibility) and a manager activity log.
- Two-factor login (TOTP and recovery codes), optionally required for managers or everyone.
- Personal API tokens and the read API (`docs/reference/contracts/read-api.md`, 1.0): `/me`, `/claims`, `/titles`, `/releases`, `/tools` and `/requests`.
- Contribution module (decision 0004), off by default: points per completion, windows, minimums per label, warnings and adjustments.
- Tools module and forum module, both off by default.
- Branding, themes, site and personal CSS. File pickers (logo, favicon, avatar, files for CSS) are a button like any other, not the browser's own "Browse…" control, so they match the theme; `--control-height` sets the height of fields and drop-downs. Every built-in style, each component's own included, sits in a cascade layer, so custom CSS beats it with a plain selector: no `!important`, no repeating a class to out-rank it (`docs/operating/theming.md`, "When a rule still loses").
- A grouped header: Browse, Claims, Releases and Manage menus beside Forum and Tools, with counts carried onto each menu's button. Below 64rem a menu button opens the same links in a side drawer, so the header never scrolls sideways.
- **Settings** is split into six tabs, a page each like Releases: Group, Variants, Releases, Modules, Moderation and Appearance (`/settings`, `/settings/variants`, …). Leaving the Variants tab with unapplied edits asks first.
- **Settings → Navigation**: managers choose which header links members see (`nav.hidden`). Browse and My claims always show; managers see every link; a hidden page still opens by URL.
- A home page after sign-in: News, My status (active claims, contribution standing, tools to confirm), open requests, recent releases and claims, and a few suggestions. Sections hide when their module is off or their page is hidden from members. Browse is now just the title list; the logo links home.

### Installation and security
- Docker Compose install, catalog setups, HTTPS, upgrading and backups (`docs/operating/installation.md`); every environment variable and setting in `docs/operating/configuration.md`; extensions in `docs/extensions/`.
- `enc0re web` and `enc0re worker` check extensions and apply migrations before starting. Tag-triggered image publishing to GHCR.
- Failed logins limited per client address; security headers on every response; API responses not cached.
- MIT `LICENSE` and `THIRD_PARTY_NOTICES.md`, both in the image under `/app/`; the frontend serves `/third-party-licenses.txt`.
