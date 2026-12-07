# Enc0re

Self-hosted release claims for encoding groups. Members find a movie or season, claim the variant they're working on, and the claim clears automatically when the matching release appears.

Scope and roadmap: [PROJECT_PLAN.md](PROJECT_PLAN.md). Changes per version: [CHANGELOG.md](CHANGELOG.md).

## Layout

| Path | What |
| --- | --- |
| `backend/` | FastAPI + SQLAlchemy + Alembic (Python 3.12+, uv). Web and worker share one codebase. |
| `frontend/` | SvelteKit single-page app built with the static adapter (Node ≥ 22.17, pnpm 11). |
| `adapters/reference/` | Reference release source and completion consumer, a separate package built only against the contracts. |
| `adapters/testkit/` | Adapter test kit: a fake core and pytest checks for extensions. |
| `scripts/upgrade_check.py` | Upgrade check: an older core and this one from wheels, with the reference adapter, on one database (CI job `upgrade`). |
| `docs/contracts/` | Extension contracts: registration and compatibility policy, release sources, completion consumers; the read API for members' tools. |
| `docs/decisions/` | Architecture decision records. |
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

A component's `<style>` rules go inside `@layer components { … }`, so that site, theme and personal CSS win over them (see [docs/theming.md](docs/theming.md#writing-styles-inside-the-app)).

From the backend directory, run `uv run enc0re create-manager admin`, then sign in at the dev server URL. For optional browser setup, see [the install guide](docs/install.md#7-first-run-setup).

To feed releases in, add a source under **Releases → Sources**, set the group's release tags under **Settings → Releases → Release matching**, and run the reference adapter (see [adapters/reference/README.md](adapters/reference/README.md)).

## Deploy

```sh
cp .env.example .env               # fill it in
docker compose up -d
```

- [docs/install.md](docs/install.md): installing with Compose, connecting TMDB-Service (shared, remote or bundled), HTTPS behind a reverse proxy, first-run setup, upgrading.
- [docs/configuration.md](docs/configuration.md): every environment variable and instance setting.
- [docs/extensions.md](docs/extensions.md): writing, testing and installing release sources and completion consumers.

## License

MIT, see [LICENSE](LICENSE). Third-party software in the image and the web interface, and TMDB's terms: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
