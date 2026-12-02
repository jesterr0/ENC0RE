# Claims

Self-hosted release claims for encoding groups. Members find a movie or season, claim the variant they're working on, and the claim clears automatically when the matching release appears.

Status: milestones 0–3 done (catalog, member workflow, release automation). Scope and roadmap: [PROJECT_PLAN.md](PROJECT_PLAN.md). Progress log: [docs/HANDOFF.md](docs/HANDOFF.md).

## Layout

| Path | What |
| --- | --- |
| `backend/` | FastAPI + SQLAlchemy + Alembic (Python 3.12+, uv). Web and worker share one codebase. |
| `frontend/` | SvelteKit single-page app built with the static adapter (Node ≥ 22.17, pnpm 11). |
| `adapters/reference/` | Reference release source and completion consumer, a separate package built only against the contracts. |
| `docs/contracts/` | Extension contracts: release sources and completion consumers (drafts until milestone 4). |
| `docs/decisions/` | Architecture decision records. |
| `spike/` | Throwaway milestone 0 benchmark. |
| `compose.yaml`, `Dockerfile` | Deployment. |

## Develop

Needs PostgreSQL. The defaults assume `postgres:postgres@localhost:5432`.

```sh
# backend
cd backend
uv sync
uv run pytest                      # creates claims_test* databases
# Put settings in backend/.env (gitignored; see .env.example) or export them:
#   CLAIMS_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/claims_dev
#   CLAIMS_CATALOG_DATABASE_URL=postgresql+psycopg://user:pw@host:5432/tmdb   # TMDB-Service DB
#   CLAIMS_SECURE_COOKIES=false
uv run claims migrate
uv run claims catalog-refresh      # or run `uv run claims worker`
uv run claims web --port 8080
uv run claims worker               # matching, event delivery, expiry, catalog refresh
uv run claims reparse              # match stored sightings again after a parser fix

# frontend (second terminal)
cd frontend
pnpm install
pnpm dev                           # proxies /api to :8080
```

Open the dev server URL. A fresh install sends you to first-run setup to create the manager account.

To feed releases in, add a source under **Releases → Sources**, set the group's release tags under **Settings → Release matching**, and run the reference adapter (see [adapters/reference/README.md](adapters/reference/README.md)).

## Deploy

```sh
cp .env.example .env               # fill it in
docker compose up -d --build
```

Add `--profile bundled-catalog` to run TMDB-Service alongside the app instead of using an external one.
