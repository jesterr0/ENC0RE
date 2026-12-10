# Enc0re

Self-hosted release claims for encoding groups. Members find a movie or season, claim the variant they're working on, and the claim clears automatically when the matching release appears.

Documentation: [jesterr0.github.io/ENC0RE](https://jesterr0.github.io/ENC0RE/) — user guide, installation, and the adapter guide. The sources live in [docs/](docs/).

Changes per version: [CHANGELOG.md](CHANGELOG.md).

## Layout

| Path | What |
| --- | --- |
| `backend/` | FastAPI + SQLAlchemy + Alembic (Python 3.12+, uv). Web and worker share one codebase. |
| `frontend/` | SvelteKit single-page app built with the static adapter (Node ≥ 22.17, pnpm 11). |
| `adapters/reference/` | Reference release source and completion consumer, a separate package built only against the contracts. |
| `adapters/testkit/` | Adapter test kit: a fake core and pytest checks for extensions. |
| `scripts/upgrade_check.py` | Upgrade check: an older core and this one from wheels, with the reference adapter, on one database (CI job `upgrade`). |
| `docs/` | The documentation site (Zensical): user guide, installation, adapter guide. |
| `docs/reference/contracts/` | Extension contracts: registration and compatibility policy, release sources, completion consumers; the read API for members' tools. |
| `docs/reference/decisions/` | Architecture decision records. |
| `spike/` | Throwaway milestone 0 benchmark. |
| `compose.yaml`, `Dockerfile` | Deployment. |

## Develop

Use Git, [uv](https://docs.astral.sh/uv/), Python 3.12+ (uv selects 3.13
from `backend/.python-version`), Node 22.17+ and pnpm 11.10.0
(`frontend/package.json`). The backend needs PostgreSQL and, on Linux,
the libpq client library when using psycopg without its binary extra.
CI uses PostgreSQL 18 and Node 26.

Create an empty development database owned by the user in your connection
URL. With the default local PostgreSQL credentials, for example:

```sh
createdb -h localhost -U postgres enc0re_dev
```

Install the PostgreSQL client tools for `createdb` and the backup tests.
The database server must have `pg_trgm` and `unaccent` available and the
migration user must be able to install them into the database.

Create `backend/.env` with your local settings:

```dotenv
ENC0RE_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/enc0re_dev
ENC0RE_SECURE_COOKIES=false
# Optional read-only TMDB-Service connection for Browse and catalog-backed search
# ENC0RE_CATALOG_DATABASE_URL=postgresql+psycopg://enc0re_reader:PASSWORD@localhost:5433/tmdb
```

See the [configuration reference](docs/operating/configuration.md) for
setting defaults and which variables need to be exported. Run each block
from the repository root in its own terminal:

```sh
cd backend
uv sync --frozen
uv run enc0re migrate
uv run enc0re create-admin admin
uv run enc0re web --host 127.0.0.1 --port 8080
```

```sh
cd backend
uv run enc0re worker
```

```sh
cd frontend
pnpm install --frozen-lockfile
pnpm dev
```

Open the URL printed by Vite. It proxies `/api` and `/media` to the backend
on port 8080. For optional browser setup, see [the install guide](docs/operating/installation.md#7-first-run-setup).
With a catalog connection configured, the worker copies it on its first
due round. Use `uv run enc0re catalog-refresh` from `backend/` to copy it
on demand.

A component's `<style>` rules go inside `@layer components { … }`, so that site, theme and personal CSS win over them (see [docs/operating/theming.md](docs/operating/theming.md#writing-styles-inside-the-app)).

To feed releases in, add a source under **Releases → Sources**, set the group's release tags under **Settings → Releases → Release matching**, and run the reference adapter (see [adapters/reference/README.md](adapters/reference/README.md)).

### Run checks

From `backend/`, run `uv run pytest`. Use a disposable PostgreSQL instance.
The fixtures replace `enc0re_test` and `enc0re_test_catalog` on the server
selected by the exported `ENC0RE_TEST_ADMIN_URL`. For the backup integration
test, put `pg_dump`, `pg_restore` and `tar` on `PATH`. Use PostgreSQL client
tools that match the server's major version.

From `frontend/`, run `pnpm run check` and `pnpm run build`. The build goes
to `frontend/build/`, which the backend serves when present at startup.
Build the published guide from the repository root:

```sh
uvx --from zensical==0.1.6 zensical build --clean --strict
```

The guide build goes to `site/`. To serve it from the backend, set
`ENC0RE_DOCS_PATH=/docs` in `backend/.env` and restart the web process.
Open the guide at the backend's URL.

The upgrade check exercises two Core wheels and the reference adapter against
one database and media directory. Run it from the repository root with a
locally available older Git ref and a disposable PostgreSQL server:

```sh
uv run --project backend python scripts/upgrade_check.py --from OLD_GIT_REF
```

It recreates `enc0re_upgrade` and `enc0re_upgrade_catalog` using
`ENC0RE_TEST_ADMIN_URL`. Pass `--keep` to retain the databases and the
temporary work directory for inspection.

In CI, `UPGRADE_FROM` in the `upgrade` job selects the old ref. The image
job computes `RELEASE` from the Git ref and publishes on version tags.

### Test Core changes with extensions

From the Enc0re repo, pass the directory of your extension test stack:

```sh
./scripts/rebuild-extension-stack.sh /path/to/test-stack
```

The test stack needs a configured `.env` and a Compose build that passes
`ENC0RE_IMAGE` as a build argument to its extension Dockerfile. To use the
helper's output tag, set the stack's image to `${GROUP_IMAGE}`. The helper
sets `BUILDX_BUILDER=default`, `ENC0RE_IMAGE=enc0re:local` and
`GROUP_IMAGE=enc0re-extensions:local` when building. It builds Core from your
working tree, including uncommitted edits, then builds the extension image
and prints the command to start the stack. Run that command from the test
stack's directory.

To build directly from upstream, pass a branch or exact release tag as the second argument:

```sh
./scripts/rebuild-extension-stack.sh /path/to/test-stack main
./scripts/rebuild-extension-stack.sh /path/to/test-stack vX.Y.Z
```

The helper uses your Core checkout’s `origin` URL and existing Git authentication, so an SSH remote works with your existing SSH setup. It builds the requested ref from a temporary checkout and leaves your working tree in place. See [the extension deployment guide](docs/extensions/deploying.md) for manual build instructions.

Images built by the helper show the Git commit next to the Core version in the footer. Local builds also show `(modified)` when the checkout has uncommitted changes. For a manual Docker build, pass `ENC0RE_BUILD_REVISION` and optionally `ENC0RE_BUILD_MODIFIED=1` as build arguments to include the same metadata.

## Deploy

For production, use an exact release tag from GitHub and set `ENC0RE_IMAGE` in `.env` to the corresponding GHCR image tag. The [upgrade guide](docs/operating/upgrading.md) covers pulling the image and choosing when to apply the update.

- [docs/operating/installation.md](docs/operating/installation.md): installing with Compose, connecting TMDB-Service (shared, remote or bundled), HTTPS behind a reverse proxy, first-run setup; [upgrading](docs/operating/upgrading.md) and [backups](docs/operating/backups.md).
- [docs/operating/configuration.md](docs/operating/configuration.md): every environment variable and instance setting.
- [docs/extensions/](docs/extensions/): writing, testing and installing release sources and completion consumers.
- [docs/using/](docs/using/): the user guide, for members and for managers.

## License

MIT, see [LICENSE](LICENSE). Third-party software in the image and the web interface, and TMDB's terms: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
