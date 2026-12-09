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

Needs PostgreSQL. The defaults assume `postgres:postgres@localhost:5432`.

```sh
# backend
cd backend
uv sync
uv run pytest                      # creates enc0re_test* databases
# Put settings in backend/.env (gitignored; see .env.example) or export them:
#   ENC0RE_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/enc0re_dev
#   ENC0RE_CATALOG_DATABASE_URL=postgresql+psycopg://user:pw@host:5432/tmdb   # TMDB-Service DB
#   ENC0RE_SECURE_COOKIES=false
uv run enc0re migrate             # optional: web and worker also migrate on start
uv run enc0re catalog-refresh      # or run `uv run enc0re worker`
uv run enc0re web --port 8080
uv run enc0re worker               # matching, event delivery, expiry, catalog refresh
uv run enc0re reparse              # match stored sightings again after a parser fix

# frontend (second terminal)
cd frontend
pnpm install
pnpm dev                           # proxies /api to :8080
```

A component's `<style>` rules go inside `@layer components { … }`, so that site, theme and personal CSS win over them (see [docs/operating/theming.md](docs/operating/theming.md#writing-styles-inside-the-app)).

From the backend directory, run `uv run enc0re create-admin admin`, then sign in at the dev server URL. For optional browser setup, see [the install guide](docs/operating/installation.md#7-first-run-setup).

To feed releases in, add a source under **Releases → Sources**, set the group's release tags under **Settings → Releases → Release matching**, and run the reference adapter (see [adapters/reference/README.md](adapters/reference/README.md)).

### Test Core changes with extensions

From the Enc0re repo, pass the directory of your extension test stack:

```sh
./scripts/rebuild-extension-stack.sh /path/to/test-stack
```

The test stack needs a configured `.env` and a Compose build that uses `ENC0RE_IMAGE` for its base. The helper builds Core from your working tree, including uncommitted edits, then builds the extension image and prints the command to start the stack when you’re ready. Run that command from the test stack’s directory so Compose uses the same settings and image tags.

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
