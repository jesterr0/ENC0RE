# Installing Enc0re

This guide installs Enc0re with Docker Compose on one Linux machine, behind a reverse proxy that serves HTTPS. Every setting it mentions is described in [configuration.md](configuration.md).

You need:

- Docker Engine with the Compose plugin (`docker compose version` prints 2.x).
- A catalog source: a running [TMDB-Service](https://github.com/jessielw/TMDB-Service), or a TMDB API read access token to run one alongside Enc0re.
- For members outside your LAN: a domain name and a reverse proxy with a certificate (Caddy, nginx, Traefik). Logins need HTTPS.

## 1. Get the files

Make a directory for the installation and put the repository's files for the release you want in it, at its tag, e.g. `v0.1.0`. Only `compose.yaml`, `.env.example` and `deploy/` are needed to run a published image; the whole tree is needed to build one.

```sh
git clone --branch v0.1.0 <repository URL> enc0re
cd enc0re
```

Each installation (each group) gets its own directory, `.env`, database and media volume.

## 2. Choose the image

Pin a published release. In `.env` (created in step 3):

```sh
ENC0RE_IMAGE=ghcr.io/jesterr0/enc0re:0.1.0
```

Use the full `X.Y.Z` tag so an upgrade happens only when you change it (`X.Y` follows patch releases; `latest` follows everything). While the package is private, log in first: `docker login ghcr.io` with a GitHub token that has `read:packages`.

Without `ENC0RE_IMAGE`, Compose builds the image from the checkout as `enc0re:local` (`docker compose build`; a few minutes).

## 3. Write `.env`

```sh
cp .env.example .env
chmod 600 .env
```

Set at least:

| Variable | Value |
| --- | --- |
| `ENC0RE_DB_PASSWORD` | A long random password, e.g. from `openssl rand -hex 24`. Set it before the first start. |
| `ENC0RE_PORT` | `127.0.0.1:8080` when a reverse proxy on this machine serves the site (step 5). A different port per installation. |
| `ENC0RE_SECURE_COOKIES` | `true` (the default). Only `false` to try it out over plain HTTP on a LAN. |
| `ENC0RE_CATALOG_DATABASE_URL` | See step 4. |

`.env` holds passwords: keep it out of version control and backups that others can read.

## 4. Connect the catalog

Enc0re copies titles and seasons from TMDB-Service's database into its own. Only the worker connects to TMDB-Service, through a read-only role. Pick one of three setups.

### A. TMDB-Service in its own Compose stack on this machine (shared)

Several installations on one machine share one TMDB-Service this way. Taking one group's installation down doesn't affect the others.

1. Find the TMDB-Service database container's network:
   ```sh
   docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}} {{end}}' tmdb_postgres
   ```
2. Create the read-only role once per TMDB-Service (pick a password; installations can share the role):
   ```sh
   docker exec -i -e ENC0RE_READER_PASSWORD='…' tmdb_postgres sh < deploy/tmdb-readonly-role.sh
   ```
3. In `.env`:
   ```sh
   COMPOSE_FILE=compose.yaml:deploy/compose.shared-catalog.yaml
   ENC0RE_CATALOG_NETWORK=<the network from step 1>
   ENC0RE_CATALOG_DATABASE_URL=postgresql+psycopg://enc0re_reader:<password>@tmdb_postgres:5432/tmdb
   ```

The worker joins that network; the web container does not.

### B. TMDB-Service on another machine

Publish its PostgreSQL port on that machine, allow only this machine to reach it (firewall), and create the role as in A.2 there. Then in `.env`:

```sh
ENC0RE_CATALOG_DATABASE_URL=postgresql+psycopg://enc0re_reader:<password>@<tmdb host>:5432/tmdb
```

### C. Bundled TMDB-Service (one installation only)

Compose runs TMDB-Service next to Enc0re with the `bundled-catalog` profile. In `.env`:

```sh
TMDB_READ_ACCESS_TOKEN=<your TMDB API read access token>
TMDB_DB_PASSWORD=<random>
ENC0RE_READER_PASSWORD=<random>
ENC0RE_CATALOG_DATABASE_URL=postgresql+psycopg://enc0re_reader:<the same reader password>@tmdb_postgres:5432/tmdb
COMPOSE_PROFILES=bundled-catalog
```

Write the reader password literally in the URL. After step 6, start TMDB-Service's first import once:

```sh
docker compose exec tmdb_service manage_jobs full_sweep --force
```

The first sweep takes hours. Until it finishes, Browse has no titles.

## 5. HTTPS with a reverse proxy

Run the proxy on the host and point it at the published port. With `ENC0RE_PORT=127.0.0.1:8080`, only the proxy can reach Enc0re.

Caddy (gets a certificate by itself):

```
claims.example.org {
    reverse_proxy 127.0.0.1:8080
}
```

nginx (inside a `server` block that already has `listen 443 ssl` and a certificate):

```nginx
client_max_body_size 4m;  # avatars and ingest batches are up to 2 MB
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Then tell Enc0re to trust the proxy's forwarded headers, so its log shows real client addresses and its redirects use `https`. From inside the container, the proxy's requests come from the Docker network's gateway, not from `127.0.0.1`. When the port is published on `127.0.0.1` only, trusting any sender is safe:

```sh
ENC0RE_FORWARDED_ALLOW_IPS=*
```

Otherwise set it to the gateway's address (`docker network inspect <project>_default`, field `Gateway`). The session cookie's `Secure` flag comes from `ENC0RE_SECURE_COOKIES`, not from these headers.

## 6. Start

```sh
docker compose pull      # skip when building the image yourself
docker compose up -d
docker compose logs -f web worker
```

On every start the image runs `enc0re check` (refuses to start with a missing or incompatible extension), then `enc0re migrate` (creates or upgrades the database; web and worker take turns), then the service. `docker compose ps` should show `db` healthy and `web` and `worker` running.

## 7. First-run setup

Open the site right away: until a manager exists, anyone who reaches it can do the setup. The setup page asks for the group's name and the first manager's username and password. From the command line instead:

```sh
docker compose exec web enc0re create-manager <name>
```

## 8. First catalog copy

The worker copies the catalog in its first round after start (about 20 seconds for 1.2 million titles), then every 6 hours. The worker's log shows `catalog refreshed`. **Settings → Catalog** shows the last copy and its counts, has **Copy now**, and sets the interval. If the copy fails, the error is shown there and in the worker log, and the worker retries within 30 minutes.

## 9. Set up the group

1. **Settings → Group**: what members can claim, claim limits and lifetime.
2. **Settings → Release variants**: the variants your group releases (resolution, dynamic range…).
3. **Settings → Release matching**: your group's release tags. Until they are set, every sighting waits in review.
4. **Members**: invite members.
5. **Releases → Sources**: add a source per tracker and run its adapter with the token shown (see [extensions.md](extensions.md)).

## Upgrading

1. Read [CHANGELOG.md](../CHANGELOG.md) from your version up to the new one.
2. Back up the database and the media volume.
3. Update the files from step 1 to the new tag (`git fetch --tags && git checkout vX.Y.Z`) and set the new `ENC0RE_IMAGE` tag in `.env`.
4. `docker compose pull && docker compose up -d`. Migrations run on start.

Going back to an older version after its migrations ran is not supported; restore the backup instead.

## Useful commands

| Command | Does |
| --- | --- |
| `docker compose exec web enc0re --version` | The running version. |
| `docker compose exec web enc0re extensions` | Installed extensions, their settings and problems. |
| `docker compose exec worker enc0re catalog-refresh` | Copy the catalog now. |
| `docker compose exec worker enc0re reparse` | Match stored sightings again (after a parser fix). |
| `docker compose logs --since 1h worker` | Recent worker log. |
