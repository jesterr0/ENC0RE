# Enc0re

Self-hosted release claims for encoding groups. Members find a movie or season, claim the variant they're working on, and the claim clears automatically when the matching release appears.

Documentation: [jesterr0.github.io/ENC0RE](https://jesterr0.github.io/ENC0RE/) — user guide, installation, and the adapter guide. The sources live in [docs/](docs/).

Changes per version: [CHANGELOG.md](CHANGELOG.md).

## Layout

| Path | What |
| --- | --- |
| `core/` | The core: one Rust binary (axum, sqlx, tokio) for the web server, the worker and the operator commands. `core/PORTING.md` records the rewrite from the Python core. |
| `frontend/` | SvelteKit single-page app built with the static adapter (Node ≥ 22.17, pnpm 11). |
| `parity/` | Black-box tests of the core over HTTP (pytest, uv), with recorded snapshots. |
| `adapters/reference/` | Reference release source and completion consumer, a separate package built only against the contracts. |
| `adapters/testkit/` | Adapter test kit: fake cores and pytest checks for release sources and consumers. |
| `scripts/upgrade_check.py` | Moving an install: the last Python core sets up a group, this core adopts its database (CI job `upgrade`). |
| `docs/` | The documentation site (Zensical): user guide, installation, adapter guide. |
| `docs/reference/contracts/` | Contracts and compatibility policy: release sources, completion consumers, the read API for members' tools. |
| `docs/reference/decisions/` | Architecture decision records. |
| `spike/` | Throwaway milestone 0 benchmark. |
| `compose.yaml`, `Dockerfile` | Deployment. |

## Develop

Use Git, a Rust toolchain ([rustup](https://rustup.rs/); stable),
[uv](https://docs.astral.sh/uv/) for the tests and adapters, Node 22.17+ and
pnpm 11.10.0 (`frontend/package.json`). The core needs PostgreSQL. CI uses
PostgreSQL 18 and Node 26.

Create an empty development database owned by the user in your connection
URL. With the default local PostgreSQL credentials, for example:

```sh
createdb -h localhost -U postgres enc0re_dev
```

Install the PostgreSQL client tools for `createdb` and the backup test.
The database server must have `pg_trgm` and `unaccent` available and the
migration user must be able to install them into the database.

Create `core/.env` with your local settings:

```dotenv
ENC0RE_DATABASE_URL=postgresql://postgres:postgres@localhost:5432/enc0re_dev
ENC0RE_SECURE_COOKIES=false
# Optional read-only TMDB-Service connection for Browse and catalog-backed search
# ENC0RE_CATALOG_DATABASE_URL=postgresql://enc0re_reader:PASSWORD@localhost:5433/tmdb
```

See the [configuration reference](docs/operating/configuration.md) for
setting defaults and which variables need to be exported. Run each block
from the repository root in its own terminal:

```sh
cd core
cargo run -- migrate
cargo run -- create-admin admin
cargo run -- web --host 127.0.0.1 --port 8417
```

```sh
cd core
cargo run -- worker
```

```sh
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

Open the URL printed by Vite. It proxies `/api` and `/media` to the core
on port 8417. Uploads go to `media/` at the top of the checkout. For optional
browser setup, see [the install guide](docs/operating/installation.md#7-first-run-setup).
With a catalog connection configured, the worker copies it on its first
due round. Use `cargo run -- catalog-refresh` from `core/` to copy it
on demand.

A component's `<style>` rules go inside `@layer components { … }`, so that site, theme and personal CSS win over them (see [docs/operating/theming.md](docs/operating/theming.md#writing-styles-inside-the-app)). `pnpm run check` enforces it.

To feed releases in, add a source under **Releases → Sources**, set the group's release tags under **Settings → Releases → Release matching**, and run the reference adapter (see [adapters/reference/README.md](adapters/reference/README.md)).

### Run checks

From `core/`, run `cargo test` (no database needed) and
`cargo clippy --all-targets`.

From `parity/`, after `cargo build` in `core/`, run `uv run pytest`. Use a
disposable PostgreSQL instance: the suite replaces `enc0re_parity_rust` and a
few `enc0re_parity_rust_*` databases on the server selected by
`ENC0RE_TEST_ADMIN_URL` (default
`postgresql://postgres:postgres@localhost:5432/postgres`). Responses are
compared with the snapshots in `parity/snapshots/`; after a deliberate change
of behaviour, record them again with `PARITY_RECORD=1 uv run pytest` and
review the diff. For the backup test, put `pg_dump` and `pg_restore` matching
the server's major version on `PATH`, or set `PARITY_PG_CONTAINER` to a
container that has them (such as the database's own).

From `frontend/`, run `pnpm run check` and `pnpm run build`. The build goes
to `frontend/build/`, which the core serves when present at startup.
Build the published guide from the repository root:

```sh
uvx --from zensical==0.1.6 zensical build --clean --strict
```

The guide build goes to `site/`. To serve it from the core, set
`ENC0RE_DOCS_PATH=/docs` in `core/.env` and restart the web process.
Open the guide at the core's URL.

The upgrade check moves an install from the last Python core release to this
core. Run it from the repository root after `cargo build` in `core/`, with a
disposable PostgreSQL server:

```sh
uv run --project parity python scripts/upgrade_check.py --from 0.3.5
```

It recreates `enc0re_upgrade` and `enc0re_upgrade_catalog` using
`ENC0RE_TEST_ADMIN_URL`. Pass `--keep` to retain the databases and the
temporary work directory for inspection.

In CI, `UPGRADE_FROM` in the `upgrade` job selects the old release. The image
job computes `RELEASE` from the Git ref and publishes on version tags.

For a manual Docker build, pass `ENC0RE_BUILD_REVISION` and optionally
`ENC0RE_BUILD_MODIFIED=1` as build arguments: the footer then shows the Git
commit next to the core version, and `(modified)` for uncommitted changes.

## Releasing

1. Set the version in `core/Cargo.toml` (and `core/Cargo.lock`, with `cargo build`) and give `CHANGELOG.md` a section for it. CI fails when the section is missing.
2. Merge to `main`, then tag that commit:

    ```sh
    git switch main && git pull
    git tag -a 1.2.3 -m ""
    git push origin 1.2.3
    ```

CI runs every check, publishes the image, then writes a draft GitHub release: the changelog since the last published release, followed by GitHub's own notes. Read it over and publish it. Running the job again rewrites a draft, never a published release.

## Deploy

For production, use an exact release tag from GitHub and set `ENC0RE_IMAGE` in `.env` to the corresponding GHCR image tag. The [upgrade guide](docs/operating/upgrading.md) covers pulling the image and choosing when to apply the update.

- [docs/operating/installation.md](docs/operating/installation.md): installing with Compose, connecting TMDB-Service (shared, remote or bundled), HTTPS behind a reverse proxy, first-run setup; [upgrading](docs/operating/upgrading.md) and [backups](docs/operating/backups.md).
- [docs/operating/configuration.md](docs/operating/configuration.md): every environment variable and instance setting.
- [docs/extensions/](docs/extensions/): writing, testing and installing release sources and completion consumers.
- [docs/using/](docs/using/): the user guide, for members and for managers.

## License

MIT, see [LICENSE](LICENSE). Third-party software in the image and the web interface, and TMDB's terms: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
