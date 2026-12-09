# Installing Enc0re

This guide installs Enc0re with Docker Compose on one Linux machine, behind a reverse proxy that serves HTTPS. Every setting it mentions is described in [configuration.md](configuration.md).

You need:

- Docker Engine with the Compose plugin (`docker compose version` prints 2.x).
- A catalog source: a running [TMDB-Service](https://github.com/jessielw/TMDB-Service), or a TMDB API read access token to run one alongside Enc0re.
- For members outside your LAN: a domain name and a reverse proxy with a certificate (Caddy, nginx, Traefik). Logins need HTTPS.

## 1. Get the files

Make a directory for the installation and put the repository's files for the release you want in it, at its release tag. Only `compose.yaml`, `.env.example` and `deploy/` are needed to run a published image; the whole tree is needed to build one.

```sh
git clone --branch RELEASE_TAG REPOSITORY_URL enc0re
cd enc0re
```

Keep a stable directory for each installation and run the Compose commands
below from that directory.

| Location | Contents |
| --- | --- |
| Installation directory | Release files, including `compose.yaml` and `deploy/`. |
| `.env` next to `compose.yaml` | Host settings and secrets. Create it once and retain it during upgrades. |
| Docker named volumes | `enc0re_db` holds the database and `enc0re_media` holds uploads. The bundled catalog has its own `tmdb_db` volume. Compose prefixes these names with the project name. |
| Private backup directory | Database dumps, media archives and the matching release version. Keep a private copy of `.env` and any extension credentials as well. |

Set `COMPOSE_PROJECT_NAME` in `.env` on a fresh install if you want a stable
name independent of the directory name. For an existing installation, retain
its current project name so Compose mounts the existing volumes. An ordinary
`docker compose down` keeps the volumes. `docker compose down -v` deletes
the installation's Compose-managed volumes.

## 2. Choose the image

Pin a published release. In `.env` (created in step 3):

```sh
ENC0RE_IMAGE=ghcr.io/jesterr0/enc0re:X.Y.Z
```

Replace `X.Y.Z` with the published image version. Use the full `X.Y.Z` tag so an upgrade happens only when you change it (`X.Y` follows patch releases; `latest` follows everything). The package is public, so no login is needed; if a pull is ever denied, log in first with `docker login ghcr.io` and a GitHub token that has `read:packages`.

Without `ENC0RE_IMAGE`, Compose builds the image from the checkout as `enc0re:local` (`docker compose build`; a few minutes).

## 3. Write `.env`

```sh
install -m 600 .env.example .env
```

Set at least:

| Variable | Value |
| --- | --- |
| `ENC0RE_DB_PASSWORD` | A long random password, e.g. from `openssl rand -hex 24`. Set it before the first start. |
| `ENC0RE_PORT` | `127.0.0.1:8080` when a reverse proxy on this machine serves the site (step 5). A different port per installation. |
| `ENC0RE_SECURE_COOKIES` | `true` (the default). Only `false` to try it out over plain HTTP on a LAN. |
| `ENC0RE_CATALOG_DATABASE_URL` | The worker’s read-only catalog connection string. Choose one setup in step 4. |
| `ENC0RE_IMAGE` | The published image tag from step 2. Leave unset for a source build. |
| `ENC0RE_FORWARDED_ALLOW_IPS` | Trusted reverse proxy addresses. Set this using step 5. |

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

The worker joins that network; the web container does not. Keep
`COMPOSE_PROFILES` unset for a shared or remote catalog. The
`bundled-catalog` profile starts the local catalog services on each
`docker compose up -d` when set in `.env`.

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
access_log off;  # invite and reset URLs contain bearer tokens
client_max_body_size 4m;  # avatars and ingest batches are up to 2 MB
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Leave Caddy access logging disabled for this site. Disable raw request URL logging at any CDN or upstream proxy as well. Enc0re disables Uvicorn access logs and retains failed-login security events.

Then tell Enc0re to trust the proxy's forwarded headers, so its log shows real client addresses and its redirects use `https`. From inside the container, the proxy's requests come from the Docker network's gateway, not from `127.0.0.1`. When the port is published on `127.0.0.1` only, trusting any sender is safe:

```sh
ENC0RE_FORWARDED_ALLOW_IPS=*
```

Otherwise set it to the gateway's address (`docker network inspect <project>_default`, field `Gateway`), or a range such as `172.16.0.0/12`. The session cookie's `Secure` flag comes from `ENC0RE_SECURE_COOKIES`, not from these headers.

Get this right before members log in: Enc0re refuses logins from an address after 10 failed attempts in 15 minutes. If it doesn't trust the proxy, every member appears to come from the proxy's address, so one member's typos lock everyone out for a while. Check that the web log (`docker compose logs web`) shows members' real addresses. After 10 failures it logs `login: 10 failed attempts from <address>`.

**A CDN in front (such as Cloudflare).** The proxy then sees the CDN's addresses, not members'. Restore the client address in the proxy, trusting only the CDN's published ranges. For Cloudflare with nginx, inside the site's `server` block, one `set_real_ip_from` line per range from `https://www.cloudflare.com/ips-v4` and `ips-v6`:

```nginx
set_real_ip_from 173.245.48.0/20;   # ...and the rest of the list
real_ip_header CF-Connecting-IP;
```

Caddy: `trusted_proxies` with those ranges and `client_ip_headers CF-Connecting-IP` in its global `servers` options. The ranges change rarely; refresh them now and then.

**A proxy in a Docker container** (such as SWAG) on a shared network: don't publish a port for the proxy. Put Enc0re's `web` service on the proxy's network too (a Compose override with `networks:`), point the proxy at `http://<project>-web-1:8080`, and set `ENC0RE_FORWARDED_ALLOW_IPS` to that network's subnet (`docker network inspect <network> -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}'`).

Enc0re sends its own security headers: no framing by other sites, `nosniff`, `Referrer-Policy: no-referrer`, `no-store` on API responses. The proxy doesn't need to add them. Add `Strict-Transport-Security` at the proxy once HTTPS works.

## 6. Start

Validate the Compose configuration and prepare the image.

```sh
docker compose config --quiet
docker compose pull              # published image
```

For a source build, run `docker compose build web worker` in place of
`docker compose pull`. Compose can fetch the PostgreSQL and optional catalog
images when starting. Then start and check the installation.

```sh
docker compose up -d --no-build --wait
docker compose ps
docker compose logs --tail=100 web worker
```

Once HTTPS is routed to Enc0re, request `/api/version` on the site to verify the
running version and supported extension contracts.

On every start, `enc0re web` and `enc0re worker` first do what `enc0re check` does (refuse to start with a missing or incompatible extension), then what `enc0re migrate` does (create or upgrade the database; web and worker take turns), then serve. The same happens outside Docker. `--no-migrate` skips both, for setups that run `enc0re check` and `enc0re migrate` as a separate step. `docker compose ps` should show `db` and `web` healthy and `worker` running.

Compose drops Linux capabilities and sets no-new-privileges for the web and worker containers. When starting those services with Docker directly, use `--cap-drop=ALL --security-opt=no-new-privileges:true`.

## 7. First-run setup

Create the first Admin from a terminal on the host. The command prompts for a password:

```sh
docker compose exec web enc0re create-admin <name>
```

To reset an active account's password, including an Admin's, run
`docker compose exec web enc0re reset-password USERNAME`. For local development,
run `uv run enc0re reset-password USERNAME` from `backend/` with the web
server's database settings. Enter the new password twice at the hidden prompts.
This signs the user out, revokes pending reset links and login challenges, and
preserves their two-factor settings.

To disable or re-enable an account, run one of these commands against the same installation:

```bash
docker compose exec web enc0re disable-user USERNAME
docker compose exec web enc0re enable-user USERNAME
```

For local development, use `uv run enc0re` from `backend/` in place of
`docker compose exec web enc0re`. Disabling preserves the user's role and history,
signs them out, and revokes their API tokens and pending password reset links.
Re-enabled users must sign in again and create new API tokens as needed.
The group must keep at least one active Admin.

For browser setup instead, generate a token with `openssl rand -hex 32`, set `ENC0RE_SETUP_TOKEN` in the private `.env` file and recreate the web container. Enter the token on the HTTPS setup page with the group name and Admin credentials. Once a user exists the setup endpoint closes. Clear the token and recreate the container after setup.

After setup, use **Members** to promote an existing account to Admin. Invite links can create Members or Managers. Managers handle member onboarding, claims, releases, tools, and forum moderation, including categories. Admins control staff access, account recovery, instance settings, source credentials, and manual job runs.

## 8. First catalog copy

The worker copies the catalog in its first round after start (about 20 seconds for 1.2 million titles), then every 6 hours. The worker's log shows `catalog refreshed`. **Settings → Releases → Catalog** shows the last copy and its counts, has **Copy now**, and sets the interval. If the copy fails, the error is shown there and in the worker log, and the worker retries within 30 minutes.

## 9. Set up the group

1. **Settings → Group**: what members can claim, claim limits and lifetime.
2. **Settings → Variants → Release variants**: the variants your group releases (resolution, dynamic range…).
3. **Settings → Releases → Release matching**: your group's release tags. Until they are set, every sighting waits in review.
4. **Members**: invite members.
5. **Releases → Sources**: add a source per tracker and run its adapter with the token shown (see [extensions.md](extensions.md)).
6. **Account → Two-factor login** for each Admin and Manager, then **Settings → Group → Sign-in** → "Require two-factor login: Staff" (or Everyone).

**A lost authenticator device.** The member signs in with one of their recovery codes, or an Admin uses **Reset 2FA…** on their row in **Members** (it turns two-factor off and signs them out). If the only Admin is locked out, use the server command below.

```sh
docker compose exec web enc0re reset-two-factor <name>
```

For each release source, keep its credentials and token in an environment file
read only by that adapter. If the adapter is a Compose service with a profile,
enable that profile in the adapter's Compose project and check the service
with `docker compose ps`. Then confirm it is reporting in **Settings → Jobs**.
For a fresh database, register the sources again and update the adapters with
the new tokens. See [the adapter deployment instructions](extensions.md#installing-into-an-installation).

## Upgrading

1. Read [CHANGELOG.md](../CHANGELOG.md) from your version up to the new one.
2. Make a backup (see [Backups](#backups)).
3. Fetch tags with `git fetch --tags` and check out the exact release tag as shown on GitHub. Set `ENC0RE_IMAGE` in `.env` to the corresponding versioned GHCR image.
4. Run `docker compose pull` to download the images ahead of the upgrade. For a source build, run `docker compose build`. If you install extensions in a derived image, update its base image and build the derived image ([extensions.md](extensions.md#installing-into-an-installation)).
5. Run `docker compose config --quiet` and then `docker compose up -d --no-build --wait`. Migrations run on startup. Verify the new version at `/api/version`, then check web and worker logs.

If you deploy from a source archive, extract the new release to a temporary
directory first with its file permissions preserved. Copy the release files
into the existing installation, preserving `.env`, any local Compose
overrides and extension environment files. Compare the new `.env.example`
with your existing configuration and add any required settings. Keep the
Compose project name the same so the existing data volumes are reused.

**Upgrading from the two-role version.** Existing accounts keep their roles. After starting the new version, promote the account that will administer the instance.

```sh
docker compose exec web enc0re promote-admin <name>
```

Sign in again as that account. The upgrade revokes pending Manager invites and password-reset links. An Admin can issue replacements. For recovery, the server operator can create a new Admin with `enc0re create-admin`.

Going back to an older version after its migrations ran is not supported; restore the backup instead.

## Backups

A backup is three files:

- `database.dump`: the database without the catalog copy (the worker copies the catalog again). Themes, site CSS and personal CSS are stored here.
- `media.tar`: the media volume (logo, favicon, avatars, uploaded theme files).
- `version.txt`: the Enc0re version that made it.

### Make a backup

Run from the folder that holds `compose.yaml`, with the stack running:

```sh
umask 077   # the dump holds password hashes: only you may read it
B=backups/$(date +%F-%H%M) && mkdir -p "$B"
docker compose exec -T web enc0re --version > "$B/version.txt"
docker compose exec -T db pg_dump -U enc0re -d enc0re --format=custom --no-owner --no-privileges --exclude-table-data='catalog_(title|genre|title_genre|season|episode_group_part|movie_availability|season_availability)' > "$B/database.dump"
docker compose exec -T web tar -C /data/media -cf - . > "$B/media.tar"
```

Extensions keep their own files elsewhere (see [extensions.md](extensions.md)); back those up too. Dump the database first, then the media. A logo or avatar replaced between the two commands can go missing from the backup; run it when nobody is changing them. Keep copies on another machine. The commands fit in a nightly cron job.

### Restore a backup

The same steps restore into a new installation (another machine, or after `docker compose down -v`) and over the current one (for example after a failed upgrade).

1. On a new machine, follow steps 1 to 5 above but do not start the stack. Set `ENC0RE_IMAGE` to the version in `version.txt` or a newer one; a newer one migrates the restored database when it starts.
2. Stop the app and replace the database with an empty one:

   ```sh
   docker compose stop web worker
   docker compose up -d --wait db
   docker compose exec db dropdb -U enc0re --force --if-exists enc0re
   docker compose exec db createdb -U enc0re enc0re
   ```

3. Load the database and the media (this removes the media files that are there now):

   ```sh
   B=backups/2026-12-01-0300   # the backup to restore
   docker compose exec -T db pg_restore -U enc0re -d enc0re --no-owner --no-privileges --single-transaction --exit-on-error < "$B/database.dump"
   docker compose run --rm --no-deps -T --entrypoint sh web -c 'find /data/media -mindepth 1 -delete && tar -C /data/media -xf -' < "$B/media.tar"
   ```

4. Start: `docker compose up -d`.
5. Copy the catalog: **Settings → Releases → Catalog → Copy now**, or `docker compose exec worker enc0re catalog-refresh`. Until it finishes, Browse and title pages are empty; claims, history and settings are already back.

Members stay logged in: their sessions are part of the backup.

### Without Docker

Use the same commands without the `docker compose exec` prefixes: `pg_dump --dbname=…` and `pg_restore --dbname=…` with `ENC0RE_DATABASE_URL` minus its `+psycopg`, and `tar -C "$ENC0RE_MEDIA_DIR"`. `pg_dump` must be the same major version as the database server or newer.

## Useful commands

| Command | Does |
| --- | --- |
| `docker compose exec web enc0re --version` | The running version. |
| `docker compose exec web enc0re extensions` | Installed extensions, their settings and problems. |
| `docker compose exec worker enc0re catalog-refresh` | Copy the catalog now. |
| `docker compose exec worker enc0re reparse` | Match stored sightings again (after a parser fix). |
| `docker compose logs --since 1h worker` | Recent worker log. |
