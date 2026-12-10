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
| `ENC0RE_DB_PASSWORD` | A long, URL-safe random password, e.g. from `openssl rand -hex 24`. Compose embeds it in the database URL. Set it before the first start. |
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
2. Create the read-only role once per TMDB-Service. Generate a URL-safe
   password with `openssl rand -hex 24` and use it for both the command
   and the URL in step 3. The script uses the database container's
   `POSTGRES_USER` and `POSTGRES_DB`. If your container name or DNS alias
   differs from `tmdb_postgres`, use the actual name in the examples.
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
TMDB_DB_PASSWORD=<random hex password>
ENC0RE_READER_PASSWORD=<different random hex password>
ENC0RE_CATALOG_DATABASE_URL=postgresql+psycopg://enc0re_reader:<the same reader password>@tmdb_postgres:5432/tmdb
COMPOSE_PROFILES=bundled-catalog
```

Generate both passwords with `openssl rand -hex 24` and paste the reader
password directly into the URL. PostgreSQL uses these values to initialize
the bundled database and reader role on the first start with an empty
volume. Changing `.env` later needs a matching password change in
PostgreSQL. For a remote catalog URL, percent-encode any URL-reserved
characters in an existing password.

After step 6, start TMDB-Service's first import once:

```sh
docker compose exec tmdb_service manage_jobs full_sweep --force
```

The first sweep takes hours. Until it finishes, Browse has no titles.

## 5. HTTPS with a reverse proxy

Run the proxy on the host and point it at the published port. Compose defaults to `ENC0RE_PORT=127.0.0.1:8080`, which limits direct access to the host. If an existing `.env` sets `ENC0RE_PORT=8080`, change it to the loopback binding for a host proxy.

Caddy (gets a certificate by itself):

```
claims.example.org {
    reverse_proxy 127.0.0.1:8080
}
```

nginx (inside a `server` block that already has `listen 443 ssl` and a certificate):

```nginx
access_log off;  # invite and reset URLs contain bearer tokens
client_max_body_size 4m;  # supports the largest upload, the sign-in background
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

Leave Caddy access logging disabled for this site. Disable raw request URL logging at any CDN or upstream proxy as well. Enc0re disables Uvicorn access logs and retains failed-login security events.

Set `ENC0RE_FORWARDED_ALLOW_IPS` to the address Enc0re sees for the proxy.
With a host proxy reaching the published port, this is typically the
Docker network gateway. After starting the stack in step 6, look up its
gateway and use that address in `.env`.

```sh
docker network inspect <project>_default --format '{{range .IPAM.Config}}{{println .Gateway}}{{end}}'
```

Run `docker compose up -d` after updating the trusted address. Use
`ENC0RE_SECURE_COOKIES=true` to mark session cookies Secure.

Get this right before members log in: Enc0re refuses logins from an address after 10 failed attempts in 15 minutes. If it doesn't trust the proxy, every member appears to come from the proxy's address, so one member's typos lock everyone out for a while. Check that the web log (`docker compose logs web`) shows members' real addresses. After 10 failures it logs `login: 10 failed attempts from <address>`.

**A CDN in front (such as Cloudflare).** The proxy then sees the CDN's addresses, not members'. Restore the client address in the proxy, trusting only the CDN's published ranges. For Cloudflare with nginx, inside the site's `server` block, one `set_real_ip_from` line per range from `https://www.cloudflare.com/ips-v4` and `ips-v6`:

```nginx
set_real_ip_from 173.245.48.0/20;   # ...and the rest of the list
real_ip_header CF-Connecting-IP;
```

Caddy: `trusted_proxies` with those ranges and `client_ip_headers CF-Connecting-IP` in its global `servers` options. The ranges change rarely; refresh them now and then.

**A proxy in a Docker container** can reach Enc0re on a shared Docker
network. Add this override to `COMPOSE_FILE` and replace
`existing-proxy-network` with the proxy's network name. This keeps Enc0re
on its database network and removes the host port mapping.

```yaml
# compose.proxy.yaml
services:
  web:
    ports: !reset []
    networks: [default, proxy]

networks:
  proxy:
    name: existing-proxy-network
    external: true
```

Point the proxy at `http://<project>-web-1:8080`. Set
`ENC0RE_FORWARDED_ALLOW_IPS` to the proxy's address or a subnet dedicated
to trusted proxies. Find the subnet with
`docker network inspect <network> -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}'`.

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

For browser setup, generate a token with `openssl rand -hex 32` and set
`ENC0RE_SETUP_TOKEN` in the private `.env` file. Apply the change with
`docker compose up -d` and open `/setup` on the HTTPS site before creating
any account. Enter the token, group name and Admin credentials. Once a user
exists the setup endpoint closes. Clear the token and run
`docker compose up -d` again after setup.

After setup, use **Members** to promote an existing account to Admin. Invite links can create Members or Managers. Managers handle member onboarding, claims, releases, tools, and forum moderation, including categories. Admins control staff access, account recovery, instance settings, source credentials, and manual job runs.

## 8. First catalog copy

On a new installation with a catalog URL, the worker attempts its first
copy on startup and schedules subsequent copies every 6 hours by default.
The worker's log shows `catalog refreshed`. **Settings → Releases →
Catalog** shows the last copy and its counts, has **Copy now**, and sets
the interval. If the copy fails, the error appears there and in the worker
log. The next attempt becomes due 30 minutes after the error.

## 9. Set up the group

1. In **Settings → Group**, set the group name if you used the CLI for setup, then choose what members can claim, claim limits and lifetime.
2. **Settings → Variants → Release variants**: the variants your group releases (resolution, dynamic range…).
3. **Settings → Releases → Release matching**: your group's release tags. Until they are set, every sighting waits in review.
4. **Members**: invite members.
5. **Releases → Sources**: add a source per tracker and run its adapter with the token shown (see [Sources](../using/managers/sources.md) and [the adapter guide](../extensions/index.md)).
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
the new tokens. See [the extension deployment guide](../extensions/deploying.md).

After the first start, keep the installation current: [Upgrading](upgrading.md) walks through a release update; [Backups](backups.md) covers what to save and how to restore.

## Serving the user guide

The image includes this guide, built for its version. To let members read it on your site, set a path in `.env` and restart `web`:

```sh
ENC0RE_DOCS_PATH=/docs
```

It is then at `https://your-site/docs/`, open to anyone who can reach the site (the guide holds nothing private), and the account menu links to it. Pick a path no page of the app uses; `/docs` and `/guide` are free. The API reference stays at `/api/docs`.

To serve your group's own guide instead, point `ENC0RE_DOCS_DIR` at its build: any static site with an `index.html` whose links are relative, as MkDocs and Zensical builds are. Mount it read-only into `web`, and set `ENC0RE_DOCS_ACCESS=members` to keep it to signed-in members:

```yaml
# a compose override, in COMPOSE_FILE
services:
  web:
    volumes:
      - /srv/group-docs:/group-docs:ro
```

```sh
ENC0RE_DOCS_PATH=/docs
ENC0RE_DOCS_DIR=/group-docs/site
ENC0RE_DOCS_ACCESS=members
```

Mount the folder above the build, not the build itself, if it is replaced by renaming (a build into a new folder moved into place): a bind mount follows the original folder, so the container would keep the old build. New pages show up without a restart. `web` checks for `index.html` only when it starts, so build the guide before then. Its files must be readable by the container's `enc0re` user.

## Useful commands

| Command | Does |
| --- | --- |
| `docker compose exec web enc0re --version` | The running version. |
| `docker compose exec web enc0re extensions` | Installed extensions, their settings and problems. |
| `docker compose exec worker enc0re catalog-refresh` | Copy the catalog now. |
| `docker compose exec worker enc0re reparse` | Match stored sightings again (after a parser fix). |
| `docker compose logs --since 1h worker` | Recent worker log. |
