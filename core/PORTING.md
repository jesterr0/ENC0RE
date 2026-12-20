# Porting the core to Rust

Branch: `rust-rewrite`. The Rust core lives in `core/`. The Python core (`backend/`) was removed once parity was reached; it is in the history up to the 0.3.5 tag and the commits before its removal on this branch. The frontend (`frontend/`) is not changed: the Rust core serves the same static build and answers the same JSON API.

## What "parity" means

The Rust core is at parity when it answers every endpoint below as the Python core does (same paths, status codes, JSON bodies, cookies, headers and error shapes), runs every worker job, and has every CLI command, **with one deliberate exception: completion consumers.**

- Python consumers are loaded in-process through the `enc0re.extensions` entry point. The Rust core can't do that, and consumer delivery is out of scope until parity.
- The Rust core still writes every event to `outbox_event` in the same transaction as the change, exactly as now. When consumers come back (as polling containers, see "After parity"), the queue already exists.
- Release sources need no work: they use the HTTP ingest API, which is ported like any other endpoint.

Backwards compatibility with existing installs is not a goal beyond the one-off move described below. This becomes a major version.

## Layout

| Path | What |
| --- | --- |
| `core/Cargo.toml` | The crate: axum, sqlx (PostgreSQL), tokio, argon2. |
| `core/migrations/` | sqlx migrations, embedded in the binary. `0001_baseline.sql` is the Python schema at Alembic `0042`, checked byte-for-byte against a `pg_dump` of a database migrated by Alembic. |
| `core/src/main.rs` | CLI (`enc0re migrate`, `web`, `worker`, `adopt-database`, ...). |
| `core/src/cli.rs` | The operator commands: accounts, imports, reparse. |
| `core/src/imports.rs` | CSV imports (members, contribution history). |
| `core/src/config.rs` | `ENC0RE_*` environment, same names and defaults as `enc0re.config`. |
| `core/src/error.rs` | Errors in FastAPI's JSON shape (`{"detail": ...}`). |
| `core/src/settings.rs` | Instance settings and their defaults (`enc0re.settings`). |
| `core/src/models.rs` | Rows used across modules (`User`). |
| `core/src/auth/` | Passwords (argon2-cffi compatible), sessions, member access lock. |
| `core/src/web/` | Router, security headers, session and CSRF, permission extractors, login limiter, static files. |
| `core/src/web/routes/` | One module per Python routes module. |

Queries use sqlx's runtime API for now, so the crate builds without a database. Moving hot or complex queries to the compile-time-checked `query!` macros (with a committed `.sqlx/` cache) is planned once the port settles.

## Run it

```sh
cd core
cargo test                    # unit tests, no database needed
cargo run -- migrate          # uses ENC0RE_DATABASE_URL (a fresh database)
cargo run -- web --port 8081  # next to the Python core on 8080
```

`ENC0RE_DATABASE_URL` may keep the SQLAlchemy form (`postgresql+psycopg://...`); the driver part is dropped.

## Checking parity

`parity/` is a black-box suite (pytest + httpx, its own uv project) that talks HTTP to a running server. Until the Python core was removed the same tests ran against both cores (`PARITY_SERVER=python|rust`); the Python runs recorded the snapshots, which are now the regression record:

```sh
cd core && cargo build                       # the suite runs core/target/debug/enc0re
cd ../parity
uv run pytest                                # compare with parity/snapshots/
PARITY_RECORD=1 uv run pytest                # re-record after a deliberate change; review the diff
```

- Each run creates `enc0re_parity_rust` (from `ENC0RE_TEST_ADMIN_URL`; the suffix is the old per-core name), migrates it, and starts it on a free port. Tables are emptied before each test; ids keep counting so the servers' in-memory per-account limits don't carry over.
- Each client sends its own `X-Forwarded-For` address (127.0.0.1 is a trusted proxy), so per-address login limits don't carry over either.
- Setup the API can't do yet is plain SQL. Members get `PASSWORD_HASH`, a real argon2-cffi hash both cores verify.
- The Python core commits after it has sent the response. Database checks right after a request use `eventually(...)`.
- Worker tasks: `run_task(key)` (conftest) runs one core task once (`worker --task`). Matching tests post sightings through the ingest API, run `release-matching`, and snapshot what it wrote. Outbox event ids are UUIDs, so order events by content, not id.
- Responses too large to assert field by field (browse pages, search results) go through the `snapshot` fixture: the Python runs recorded them in `parity/snapshots/`, and a run compares against them. Ids and `*_at` timestamps are reduced to whether they are set. Snapshots are committed; `PARITY_RECORD=1` records them again from the Rust core. Hand-edited since the Python core went: `test_worker/test_points_report.json` (`minimum` as a float) and `test_branding_theming/test_themes_and_site_css.json` (the default theme by name).
- FastAPI's 422 entries also carry `ctx` and `input`. Browser routes compare only `type`, `loc` and `msg` (`answer(r)` in conftest); the ingest API matches pydantic exactly, and so does the job heartbeat (`PUT /api/ingest/v1/jobs`). Known gap: a browser-route body with a wrong JSON type or several missing fields gets the generic serde reader's single error, not pydantic's list; tests check those by status only.
- Tests were ported from `backend/tests/` area by area; logic-only tests (parser, matching, variants, contribution rules) became Rust unit tests next to the code. The golden files of Python's answers are described in `core/tests/fixtures/README.md`.
- Servers with other settings (the user guide, a frontend build, another database) come from conftest's `serve(...)`.

## Moving an install

1. Upgrade with the last Python release, so the database is at Alembic `0042`.
2. Run `enc0re adopt-database` from the Rust core. It checks the revision, records the baseline as applied (without running it), drops `alembic_version`, then applies later migrations.

A database at another revision is refused, and `enc0re migrate` refuses any Python-created database with a pointer to these steps.

## After parity

- ~~Completion consumers as small containers that poll the core, with a token, like release sources. Contract 2.0.~~ **Done** (2026-12-19). `consumers.rs` (fan-out, leases, acknowledgements), `routes/consumer_api.rs` (`/api/consumer/v2/{consumer,events,acks}`), `routes/consumers.rs` (admins add, edit, pause, rotate, delete under `/api/consumers`), migration `0002_polling_consumers.sql`, Releases → Deliveries in the frontend. Each event gets one `outbox_delivery` row per consumer (no cursor, so a late-committing transaction is never skipped); `GET .../events` leases due rows oldest first for 300 s and counts an attempt; an acknowledgement marks each delivered or failed (backoff 30 s doubling to 6 h, `failed` after 20 attempts, or when the 20th lease runs out unanswered). A paused consumer's events wait. The worker's `event-delivery` task fans out for every enabled consumer and `consumers` fails unanswered last attempts. Tests: `parity/tests/test_consumers.py` (Rust only, plain assertions; it also runs the reference consumer against the core), the test kit's `FakeConsumerCore` and `PollingConsumerChecks`. Not yet: consumers can't send status or log reports (`extension_status`/`log_entry` are keyed by source id).
- Every event a parity test makes the core write is checked against `completion-event.md`'s examples and the test kit's `sample_event` (conftest `_documented_events`); a whole-suite run fails if a documented type was never produced.
- The backend's checks that aren't endpoint parity moved before the deletion: the user guide (`test_docs_site.py`), the frontend build and media headers (`test_static_files.py`), the test kit's rules against the ingest API (`test_testkit.py`), the documented backup and restore (`test_backup.py`; needs `pg_dump`/`pg_restore` on PATH or `PARITY_PG_CONTAINER`), the configuration page (`config.rs` test module `documented`) and the component style layers (`frontend/scripts/check-style-layers.mjs`, run by `pnpm run check`). Porting the guide test found that a symlink inside the guide or frontend folder served a file outside it; both now refuse it (`static_files::contained`).
- ~~Delete `backend/`, the in-process adapter parts and the Python CI jobs; switch the Dockerfile to the Rust binary.~~ **Done** (2026-12-19). The image is `debian:trixie-slim` with the binary (153 MB, no Python); crate licenses go to `/app/rust-third-party-licenses.html` (cargo-about, `core/about.toml`). `enc0re health` replaced the compose health check's Python one-liner; `check`/`extensions` and `ENC0RE_EXTENSIONS` are gone, as are the reference adapter's `EXTENSION` entry point and the kit's `registration.py`. CI: `core` (cargo test, clippy with dead code allowed, ruff on adapters/scripts, the parity suite), `adapters`, `upgrade` (`scripts/upgrade_check.py`: 0.3.5 sets up a group, the Rust core adopts its database, the reference source and consumer complete a claim), `frontend`, `image`. Found on the way: `ENC0RE_LOG_LEVEL=WARNING` silenced all logging (tracing reads "warning" as a module name; now mapped to `warn`).

## Order of work

Each step ends with its endpoints passing the parity suite.

1. Foundation: config, database, migrations, errors, settings, security headers, sessions, CSRF, permissions, static files, health/version. **Done.**
2. Auth: setup, login (with two-factor), logout, session, password reset links, invites, two-factor, API tokens. **Done** (49 parity tests pass on both cores). Issuing invites and reset links lives in the members routes (step 6).
3. Catalog: search, browse, genres, variants, qualifiers, catalog status and refresh. **Done** (63 parity tests). The variant profile module (`variants.rs`) is ported with its unit tests. The TMDB-Service projection copy itself runs in the worker (step 9).
4. Variants and claims: claim, edit, renew, extend, cancel, delete, completion requests, history, title page. **Done** (94 parity tests). Expiry and reminders are written (`claiming::expire_due_claims`, `remind_expiring_claims`) and get their parity tests with the worker (step 9); completion comes with matching (step 5); editing the profile with the group settings (step 6).
5. Ingest and matching: parser, sightings, review queue, requests. Parser and the ingest API done (payload validation checked against `core/tests/fixtures/ingest_golden.json`). Release matching done (`matching/{decide,apply,complete,queue}.rs`, contribution award, review alerts; 9 parity tests run the task with `enc0re worker --task release-matching`). Request matching done (`matching/requests.rs`; 5 parity tests in `test_request_matching.py`: the decision table, manager-set titles, layered values, fulfilment marks, `request.opened` announcements). Sources, releases, requests, source-jobs and review routes done (`test_sources_releases.py`, `test_requests_jobs.py`, `test_review.py`). **Done** apart from `POST /api/ingest/v1/logs` (step 7) and `enc0re reparse` (step 10). `GET /api/consumers` now serves contract 2.0 consumers (see "After parity").
6. Members, group settings, labels, blocks, branding, theming, avatars, CSS checks. **Done** (`test_labels_blocks.py`, `test_members.py`, `test_group.py`, `test_branding_theming.py`). Bodies whose 422s must list nested locations go through `web/pyval.rs` (pydantic-style checks; `profile_body.rs` for `ProfileDef`). `css.rs` ports the tinycss2 tokenizer and stylesheet parser, so refusals match word for word with line and column. Also `GET /api/branding/favicon` and `/media/css/{name}`. Parity servers write uploads to `parity/.media-<core>`. Known gaps: an SVG that is not valid XML is refused with roxmltree's wording, not expat's (same status and prefix); group tags differing only in case sort in set order in Python (random), so tests avoid them; time zones come from walking the system zoneinfo folders, as Python does without the tzdata package.
7. Contribution, tools, forum, checklists, suggestions, inbox, stats, activity, logs, ops. **Done.** Activity, stats, inbox, overview, worker status, ops, logs, suggestions, checklists, contribution, tools and forum are done (`test_activity.py`, `test_stats.py`, `test_inbox_overview_jobs.py`, `test_ops_logs.py`, `test_suggestions.py`, `test_checklists.py`, `test_contribution.py`, `test_tools.py`, `test_forum.py`). Markdown (`markdown.rs`: markdown-it + ammonia, the library nh3 wraps) is checked against `core/tests/fixtures/markdown_golden.json`; it differs from markdown-it in two places the renderer patches (an empty blockquote, an unclosed fence at the end of text without a final newline). `contribution::refresh_standings` is written and runs after a settings change; the worker's standings task comes with step 9. `PUT /api/contribution/entries/{id}/points` answers with that entry's points as sent, not as the column rounded them: the Python session still holds the changed entry, and the Rust core repeats that. `activity::changes` compares as Python's `==` does (`activity::py_eq`: 1 == 1.0 == true). Checklist ETags embed Python's `str()` of a float timestamp; the tests rebuild them from the database. pydantic's `strip_whitespace` strips as Rust's `trim` does (pydantic-core), not as Python's `str.strip` (`pyval::py_strip`): `\x1c`–`\x1f` survive it. The core's own warnings and errors are stored in `log_entry` by `log_handler.rs` (step 9). Every JSON decode error now reports Python's character offset (`pyval::json_error`, a port of the C scanner's error positions), and `Body<T>` no longer needs a JSON content type, as FastAPI doesn't. `ingest::timestamp::parse_date` reads a `date` query value as pydantic does, errors included; `pyval::py_int` is Python's `int()` of a string. Python answers 500 where the Rust core answers 422 or proceeds: an unknown action key in the activity log, a stats range reaching year 0 or past 9999, and a log report time that matches the pattern but isn't a real time (Feb 30, hour 25, offset 24:00).
8. Read API v1 (read and write). **Done** (`routes/read_api.rs`, `test_read_api.py`). The token is checked inside each handler (`Bearer::read` / `Bearer::write`), after a body that isn't JSON has been refused: FastAPI decodes the body before it runs any dependency. Wrong tokens count toward the login limit of the address, as in Python. Browser-route errors with a plain message get this contract's codes (`v1_error`: forbidden, not_found, conflict, invalid). Every body is validated by hand, so 422s list every field as pydantic does (a `dict[str, str | None]` counts its valid items and reports only `too_long`, "not more", once past the limit). The claim check reuses `claims::eligibility`; the list routes reuse the checklist access rules.
9. Worker: every job in `enc0re.worker.main`. **Done** (`worker/mod.rs`, `worker/status.rs`, `catalog/sync.rs`, `log_handler.rs`; `test_worker.py`, `test_catalog_sync.py`). The loop runs every task in order each `ENC0RE_WORKER_POLL_SECONDS`, answers manager requests between passes, keeps a heartbeat every 15 s, records results as the Python worker does (`finished_at` in pydantic's form, requests cleared only when unchanged), reports a task that starts failing as `ops.error`, then refreshes the catalog when due; SIGINT/SIGTERM stop it after the current task. `worker --task <key>` still runs one task once. `consumers` and `event-delivery` did nothing at parity; they now serve contract 2.0 consumers (see "After parity"). The catalog refresh copies with sqlx's COPY and swaps as Python does; `enc0re catalog-refresh` runs it once. `log_handler.rs` is a tracing layer for `web` and `worker` at `ENC0RE_LOG_DB_LEVEL`: events are queued (1,000, oldest dropped) and a task writes batches through `logs::Collapser`; the logger name is the event target with `::` as `.`. Known differences: a failed task's stored message names a generic class (`DatabaseError`, `OperationalError`, `Error`) where Python names the exception's class; a stored log line carries the error in its message, not a separate traceback; a route's unhandled error is logged as `enc0re.error`, not `uvicorn.error`; sqlx exposes no TCP keepalives, so a catalog source that goes silent mid-copy is given up after 5 minutes without data instead of about one. The points report sends `minimum` as a float (`5.0`) as the contract documents it; Python repeated the setting as stored (`5`), and the snapshot was changed by hand.
10. CLI: every command in `enc0re.cli`. **Done** (`cli.rs`, `imports.rs`; `test_cli.py` runs each command as a subprocess of the core under test, without a terminal). `migrate`, and `web`/`worker` unless `--no-migrate`, seed branding from `ENC0RE_BRANDING_*` after migrating (`branding::seed_from_env`). Password prompts follow `getpass`: echo off on `/dev/tty`, else a warning and a line from standard input; `create-*` take `ENC0RE_NEW_PASSWORD`. The imports read CSV as Python's `csv` module does (excel dialect, universal newlines, its line numbers), dates as Python 3.13's C `datetime.fromisoformat` (which accepts more than the pure-Python one: `10.5`, `10:30:15:00`) and points as `Decimal` (underscores anywhere, any Unicode digit); `core/tests/fixtures/imports_golden.json` holds Python's answers for all three. `check` and `extensions` remain, print one line and succeed: no extensions load in process. Logs now go to standard error, as Python's logging does. Known differences: a CSV row with more values than the header has columns stops the Python CLI with a traceback (`AttributeError`), the Rust core names the line and exits 1; a points value large enough that Python's `abs()` overflows (`1e999999999999`) is a traceback there and an ordinary refusal here; the no-terminal password warning is one line, without Python's `GetPassWarning` source line.

## Benchmark

`parity/bench.py` seeds 20,000 titles with releases and claims, then measures
one core (Rust: the release build). Run each core with the other stopped:
`cd parity && uv run python bench.py rust --concurrency 4`.

After step 6 (2026-12-19, 16 cores, WSL2, Postgres 18 local), concurrency 4,
1,000 requests per scenario (login 50, ingest 20 batches):

| Scenario | Python req/s | Rust req/s | Python p95 | Rust p95 |
|---|---|---|---|---|
| browse | 140 | 182 | 80 ms | 72 ms |
| search | 203 | 497 | 23 ms | 9 ms |
| claim check | 87 | 386 | 52 ms | 11 ms |
| login (Argon2) | 42 | 37 | 123 ms | 143 ms |
| ingest, 500 per batch | 41 | 61 | 154 ms | 75 ms |

Memory: Python 139 MiB idle and 162 MiB after; Rust 10 MiB and 26 MiB.

- At concurrency 16 the Python client itself is the limit for Rust (100% CPU),
  so those runs understate Rust: search 440 req/s against Python's 176, claim
  check 376 against 75. Python is one uvicorn process; its latency grows with
  queueing (claim check p50 207 ms at concurrency 16, Rust 21 ms).
- Browse was bound by its SQL in both cores (same p95). Postgres kept no
  statistics for `coalesce(season_number, -1)`, so it guessed a handful of
  active claims per variant and scanned all of them again for every title:
  a deep movie page for the claimed variant took 78 ms. Migration 0004 adds
  expression statistics; since then (2026-12-19, same setup) browse runs at
  322 req/s, p50 12 ms, p95 17 ms (was 183 req/s, p95 73 ms).
- Login is Argon2: Rust's `argon2` crate is slower than argon2-cffi (see the
  handoff). It only affects sign-in.

## CLI commands

- [x] `migrate`
- [x] `web` (server only; routes as ticked below)
- [x] `worker`
- [x] `adopt-database` (new)
- [x] `check`, `extensions` (kept as one-line stubs: no in-process extensions)
- [x] `create-admin`, `create-manager`
- [x] `disable-user`, `enable-user`
- [x] `reset-password`, `reset-two-factor`, `promote-admin`
- [x] `import-members`, `import-contribution`
- [x] `catalog-refresh`
- [x] `reparse`

## Endpoints

Generated from the Python app's OpenAPI schema (221 operations).

### meta (2)
- [x] `GET /api/health`
- [x] `GET /api/version`

### auth (12)
- [x] `GET /api/session`
- [x] `POST /api/setup`
- [x] `POST /api/auth/login`
- [x] `POST /api/auth/reset-request`
- [x] `POST /api/auth/login/two-factor`
- [x] `POST /api/auth/logout`
- [x] `GET /api/account/email`
- [x] `PUT /api/account/email`
- [x] `PUT /api/account/password`
- [x] `GET /api/links/{token}`
- [x] `POST /api/invites/accept/{token}`
- [x] `POST /api/password-reset/{token}`

### catalog (8)
- [x] `GET /api/browse`
- [x] `GET /api/search`
- [x] `GET /api/genres`
- [x] `GET /api/variants`
- [x] `GET /api/qualifiers`
- [x] `POST /api/qualifiers/{qualifier_key}/values`
- [x] `GET /api/catalog/status`
- [x] `POST /api/catalog/refresh`

### checklists (12)
- [x] `GET /api/lists`
- [x] `POST /api/lists`
- [x] `GET /api/lists/{list_id}`
- [x] `PATCH /api/lists/{list_id}`
- [x] `DELETE /api/lists/{list_id}`
- [x] `POST /api/lists/{list_id}/items`
- [x] `PATCH /api/lists/{list_id}/items/{item_id}`
- [x] `DELETE /api/lists/{list_id}/items/{item_id}`
- [x] `GET /api/lists/{list_id}/export`
- [x] `PUT /api/lists/{list_id}/visibility`
- [x] `PUT /api/lists/{list_id}/members`
- [x] `DELETE /api/lists/{list_id}/members/{user_id}`

### members (11)
- [x] `GET /api/members`
- [x] `PATCH /api/members/{user_id}`
- [x] `DELETE /api/members/{user_id}/avatar`
- [x] `GET /api/avatars`
- [x] `PUT /api/account/avatar`
- [x] `DELETE /api/account/avatar`
- [x] `POST /api/members/{user_id}/password-reset`
- [x] `DELETE /api/members/{user_id}/reset-request`
- [x] `GET /api/invites`
- [x] `POST /api/invites`
- [x] `POST /api/invites/{invite_id}/revoke`

### group (6)
- [x] `GET /api/group`
- [x] `PATCH /api/group`
- [x] `POST /api/variant-profile/preview`
- [x] `PUT /api/variant-profile`
- [x] `POST /api/variant-profile/try`
- [x] `GET /api/variant-profile/review`

### claims (13)
- [x] `GET /api/claims/check`
- [x] `POST /api/claims`
- [x] `PATCH /api/claims/{claim_id}`
- [x] `DELETE /api/claims/{claim_id}`
- [x] `GET /api/claims/{claim_id}`
- [x] `POST /api/claims/{claim_id}/cancel`
- [x] `POST /api/claims/{claim_id}/completion-request`
- [x] `POST /api/claims/{claim_id}/renew`
- [x] `POST /api/claims/{claim_id}/extend`
- [x] `GET /api/claims/active`
- [x] `GET /api/me/claims`
- [x] `GET /api/claims/history`
- [x] `GET /api/titles/{media_type}/{tmdb_id}/history`

### suggestions (8)
- [x] `GET /api/suggestions`
- [x] `POST /api/suggestions/hide`
- [x] `POST /api/suggestions/unhide`
- [x] `GET /api/suggestions/hidden`
- [x] `POST /api/suggestions/removals`
- [x] `GET /api/suggestions/removals`
- [x] `PUT /api/suggestions/removals/{request_id}/decision`
- [x] `PUT /api/suggestions/removals/{request_id}/restore`

### inbox (3)
- [x] `GET /api/inbox`
- [x] `GET /api/inbox/counts`
- [x] `PUT /api/inbox/{notice_id}/read`

### branding (4)
- [x] `GET /api/branding`
- [x] `PATCH /api/branding`
- [x] `PUT /api/branding/{kind}`
- [x] `DELETE /api/branding/{kind}`

### sources (4)
- [x] `GET /api/sources`
- [x] `POST /api/sources`
- [x] `PATCH /api/sources/{source_id}`
- [x] `POST /api/sources/{source_id}/rotate-token`

### other (3)
- [x] `GET /api/source-jobs`
- [x] `POST /api/source-jobs/{source_id}/{job_key}`
- [x] `PUT /api/ingest/v1/jobs`

### jobs (2)
- [x] `GET /api/worker-status`
- [x] `POST /api/worker-status/tasks/{key}`

### releases (1)
- [x] `GET /api/releases`

### review (13)
- [x] `GET /api/sightings`
- [x] `POST /api/sightings/{sighting_id}/dismiss`
- [x] `POST /api/sightings/{sighting_id}/rematch`
- [x] `POST /api/sightings/{sighting_id}/confirm`
- [x] `POST /api/sightings/{sighting_id}/resolve`
- [x] `DELETE /api/sightings/{sighting_id}/resolve`
- [x] `POST /api/sightings/bulk`
- [x] `POST /api/claims/{claim_id}/complete`
- [x] `GET /api/completion-requests`
- [x] `POST /api/claims/{claim_id}/completion-decision`
- [x] `GET /api/consumers`
- [x] `GET /api/deliveries`
- [x] `POST /api/deliveries/{delivery_id}/retry`

### theming (10)
- [x] `POST /api/theming/check-css`
- [x] `GET /api/theming`
- [x] `PATCH /api/theming`
- [x] `POST /api/theming/themes`
- [x] `PATCH /api/theming/themes/{theme_id}`
- [x] `DELETE /api/theming/themes/{theme_id}`
- [x] `POST /api/theming/assets`
- [x] `DELETE /api/theming/assets/{name}`
- [x] `GET /api/account/appearance`
- [x] `PATCH /api/account/appearance`

### api tokens (5)
- [x] `GET /api/account/tokens`
- [x] `POST /api/account/tokens`
- [x] `DELETE /api/account/tokens/{token_id}`
- [x] `GET /api/members/{user_id}/tokens`
- [x] `DELETE /api/members/{user_id}/tokens/{token_id}`

### contribution (9)
- [x] `GET /api/contribution/settings`
- [x] `PATCH /api/contribution/settings`
- [x] `GET /api/contribution/me`
- [x] `POST /api/contribution/notice/dismiss`
- [x] `GET /api/contribution/members`
- [x] `GET /api/contribution/members/{member_id}`
- [x] `POST /api/contribution/members/{member_id}/adjustments`
- [x] `PUT /api/contribution/entries/{entry_id}/points`
- [x] `POST /api/contribution/members/{member_id}/recompute`

### labels (6)
- [x] `GET /api/labels`
- [x] `POST /api/labels`
- [x] `PATCH /api/labels/{label_id}`
- [x] `DELETE /api/labels/{label_id}`
- [x] `PUT /api/labels/order`
- [x] `PUT /api/members/{user_id}/labels`

### blocks (3)
- [x] `GET /api/blocks`
- [x] `PUT /api/blocks`
- [x] `DELETE /api/blocks/{block_id}`

### tools (13)
- [x] `GET /api/tools/settings`
- [x] `PATCH /api/tools/settings`
- [x] `GET /api/tools`
- [x] `POST /api/tools`
- [x] `PUT /api/tools/{tool_id}/ack`
- [x] `POST /api/tools/ack-all`
- [x] `PATCH /api/tools/{tool_id}`
- [x] `DELETE /api/tools/{tool_id}`
- [x] `PUT /api/tools/order`
- [x] `POST /api/tools/{tool_id}/releases`
- [x] `PATCH /api/tools/releases/{release_id}`
- [x] `DELETE /api/tools/releases/{release_id}`
- [x] `POST /api/tools/preview`

### forum (24)
- [x] `GET /api/forum/settings`
- [x] `PATCH /api/forum/settings`
- [x] `GET /api/forum/categories`
- [x] `POST /api/forum/categories`
- [x] `PATCH /api/forum/categories/{category_id}`
- [x] `DELETE /api/forum/categories/{category_id}`
- [x] `PUT /api/forum/categories/order`
- [x] `GET /api/forum/categories/{slug}/topics`
- [x] `POST /api/forum/categories/{slug}/topics`
- [x] `GET /api/forum/titles/{media_type}/{tmdb_id}`
- [x] `GET /api/forum/topics/{topic_id}`
- [x] `PATCH /api/forum/topics/{topic_id}`
- [x] `DELETE /api/forum/topics/{topic_id}`
- [x] `POST /api/forum/topics/{topic_id}/publish`
- [x] `POST /api/forum/topics/{topic_id}/posts`
- [x] `PATCH /api/forum/posts/{post_id}`
- [x] `POST /api/forum/posts/{post_id}/remove`
- [x] `POST /api/forum/posts/{post_id}/restore`
- [x] `POST /api/forum/topics/{topic_id}/read`
- [x] `POST /api/forum/read-all`
- [x] `GET /api/forum/search`
- [x] `GET /api/forum/news`
- [x] `POST /api/forum/news/{topic_id}/dismiss`
- [x] `POST /api/forum/preview`

### activity (1)
- [x] `GET /api/activity`

### two-factor (6)
- [x] `GET /api/account/two-factor`
- [x] `POST /api/account/two-factor`
- [x] `DELETE /api/account/two-factor`
- [x] `POST /api/account/two-factor/confirm`
- [x] `POST /api/account/two-factor/recovery-codes`
- [x] `POST /api/members/{user_id}/two-factor/reset`

### stats (1)
- [x] `GET /api/stats`

### requests (6)
- [x] `GET /api/requests`
- [x] `GET /api/requests/settings`
- [x] `PATCH /api/requests/settings`
- [x] `GET /api/requests/review`
- [x] `POST /api/requests/{request_id}/title`
- [x] `POST /api/requests/{request_id}/dismiss`

### overview (1)
- [x] `GET /api/settings/overview/review-queues`

### ops (3)
- [x] `GET /api/settings/overview/extension-status`
- [x] `GET /api/settings/points-report`
- [x] `PUT /api/settings/points-report`

### logs (4)
- [x] `GET /api/settings/logs`
- [x] `GET /api/settings/logs/components`
- [x] `GET /api/settings/logs/config`
- [x] `PUT /api/settings/logs/config`

### read api v1 (18)
- [x] `GET /api/v1/me`
- [x] `GET /api/v1/claims`
- [x] `POST /api/v1/claims`
- [x] `GET /api/v1/titles/{media_type}/{tmdb_id}`
- [x] `GET /api/v1/releases`
- [x] `GET /api/v1/tools`
- [x] `GET /api/v1/requests`
- [x] `GET /api/v1/lists`
- [x] `POST /api/v1/lists`
- [x] `GET /api/v1/lists/{list_id}`
- [x] `PATCH /api/v1/lists/{list_id}`
- [x] `POST /api/v1/lists/{list_id}/items`
- [x] `PATCH /api/v1/lists/{list_id}/items/{item_id}`
- [x] `DELETE /api/v1/lists/{list_id}/items/{item_id}`
- [x] `GET /api/v1/lists/{list_id}/export`
- [x] `GET /api/v1/claims/check`
- [x] `POST /api/v1/claims/{claim_id}/cancel`
- [x] `POST /api/v1/claims/{claim_id}/renew`

### ingest (9)
- [x] `GET /api/ingest/v1/source`
- [x] `POST /api/ingest/v1/sightings`
- [x] `POST /api/ingest/v1/withdrawals`
- [x] `GET /api/ingest/v1/items`
- [x] `POST /api/ingest/v1/requests`
- [x] `POST /api/ingest/v1/request-withdrawals`
- [x] `GET /api/ingest/v1/request-items`
- [x] `POST /api/ingest/v1/status`
- [x] `POST /api/ingest/v1/logs`
