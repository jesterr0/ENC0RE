# Enc0re

Self-hosted release claims for encoding groups. Members find a movie or season, claim the variant they're working on, and the claim clears automatically when the matching release appears.

Status: milestones 0–3 done (catalog, member workflow, release automation). Scope and roadmap: [PROJECT_PLAN.md](PROJECT_PLAN.md). Progress log: [docs/HANDOFF.md](docs/HANDOFF.md). Changes per version: [CHANGELOG.md](CHANGELOG.md).

## Layout

| Path | What |
| --- | --- |
| `backend/` | FastAPI + SQLAlchemy + Alembic (Python 3.12+, uv). Web and worker share one codebase. |
| `frontend/` | SvelteKit single-page app built with the static adapter (Node ≥ 22.17, pnpm 11). |
| `adapters/reference/` | Reference release source and completion consumer, a separate package built only against the contracts. |
| `docs/contracts/` | Extension contracts: registration and compatibility policy, release sources, completion consumers. |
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
uv run enc0re migrate
uv run enc0re catalog-refresh      # or run `uv run enc0re worker`
uv run enc0re web --port 8080
uv run enc0re worker               # matching, event delivery, expiry, catalog refresh
uv run enc0re reparse              # match stored sightings again after a parser fix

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

The worker copies the catalog from TMDB-Service into Enc0re's database every 6 hours by default. Managers change the interval, see the last copy and start one now under **Settings → Catalog** (or from Browse). Only the worker connects to TMDB-Service; the site reads its own copy, so a TMDB-Service outage only delays updates.

### Sharing one TMDB-Service

Several groups on one machine each run their own Enc0re installation (their own directory, `.env` and database) and share one TMDB-Service, run as its own Compose stack. Don't bundle it into one group's installation: taking that group down would cut off the others.

1. Find TMDB-Service's Postgres container and its network: `docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' tmdb_postgres`.
2. Create the read-only role once (pick a password):
   ```sh
   docker exec -i -e ENC0RE_READER_PASSWORD='…' tmdb_postgres sh < deploy/tmdb-readonly-role.sh
   ```
3. In each installation's `.env`:
   ```sh
   COMPOSE_FILE=compose.yaml:deploy/compose.shared-catalog.yaml
   ENC0RE_CATALOG_NETWORK=<the network from step 1>
   ENC0RE_CATALOG_DATABASE_URL=postgresql+psycopg://enc0re_reader:<password>@tmdb_postgres:5432/tmdb
   ENC0RE_PORT=<a different port per installation>
   ```
4. `docker compose up -d --build`. The worker's log shows `catalog refreshed` once the copy is done.

Each installation keeps its own copy of the catalog (about 20 seconds per refresh for 1.2M titles).
