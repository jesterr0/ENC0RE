# Deploy your extension

How an extension gets into a running Enc0re installation. The two capabilities install differently: a **consumer** (and any registration) is read inside Enc0re's image, so it goes into a derived image; a **release source** only needs to reach Enc0re over HTTP, so it runs as its own process.

## A consumer (and the registration)

Consumers and registrations are read inside Enc0re's image, so install the extension into a derived image. Next to `compose.yaml`:

```dockerfile
# Dockerfile.extensions
# The image your installation runs: a published release, or enc0re:local
# when you build Enc0re from the checkout (docs/operating/installation.md, step 2).
ARG ENC0RE_IMAGE
FROM ${ENC0RE_IMAGE}
USER root
# Hold every package Enc0re already has at its version, so a clash fails the
# build instead of changing Enc0re. (Only `name==version` lines: the freeze also
# lists Enc0re itself as a bare file:// path, which a constraints file rejects.)
RUN uv pip freeze --python /opt/venv/bin/python | grep -E '^[A-Za-z0-9._-]+==' > /tmp/enc0re.txt
# From an index, pinned:
RUN uv pip install --python /opt/venv/bin/python -c /tmp/enc0re.txt my-tracker==1.2.0
# Or from a wheel next to this file:
# COPY my_tracker-1.2.0-py3-none-any.whl /tmp/
# RUN uv pip install --python /opt/venv/bin/python -c /tmp/enc0re.txt /tmp/my_tracker-1.2.0-py3-none-any.whl
USER enc0re
```

```yaml
# compose.extensions.yaml
services:
  web:
    image: enc0re-local:0.1.0-ext
    build:
      context: .
      dockerfile: Dockerfile.extensions
      args: {ENC0RE_IMAGE: "${ENC0RE_IMAGE:?set ENC0RE_IMAGE in .env}"}
  worker:
    image: enc0re-local:0.1.0-ext
    build:
      context: .
      dockerfile: Dockerfile.extensions
      args: {ENC0RE_IMAGE: "${ENC0RE_IMAGE:?set ENC0RE_IMAGE in .env}"}
    volumes:
      - enc0re_ext:/data/ext   # the extension's own files

volumes:
  enc0re_ext:
```

A consumer runs in the worker as the unprivileged `enc0re` user, which can write only to `/data/media` (Enc0re's uploads; served to anyone, so not for an extension's state) and `/data/ext`. Keep the extension's files under `/data/ext` on a volume, as above, so they survive a rebuild; a consumer that remembers delivered event IDs in a file would otherwise forget them and post again. Back that volume up along with Enc0re ([Backups](../operating/backups.md)), e.g. `docker compose exec -T worker tar -C /data/ext -cf - . > "$B/ext.tar"`.

In `.env`, add the file to `COMPOSE_FILE` (keep any others already there), enable the extension and set its settings:

```sh
COMPOSE_FILE=compose.yaml:compose.extensions.yaml
ENC0RE_IMAGE=ghcr.io/jesterr0/enc0re:X.Y.Z
ENC0RE_EXTENSIONS=my-tracker
MY_TRACKER_API_KEY=...
MY_TRACKER_STATE_FILE=/data/ext/my-tracker.json
```

Then `docker compose build && docker compose up -d`, and check with
`docker compose exec web enc0re extensions`. When you upgrade Enc0re, set
the new base tag in `ENC0RE_IMAGE` and update the derived image tag in the
Compose override before rebuilding. [Upgrading](../operating/upgrading.md)

For a local source build, set `ENC0RE_IMAGE=enc0re:local` in `.env`. Use
Docker's default builder so the derived build can see your locally built
base image. Run the first command from the Core checkout and the second
from the extension stack directory.

```sh
BUILDX_BUILDER=default docker build -t enc0re:local .
BUILDX_BUILDER=default docker compose build
```

## A release source

A release source only needs to reach Enc0re's web address; it doesn't have to be installed in the image. Run it the way you schedule anything: a systemd timer or cron job, a container of its own, or a service in the same Compose project that reaches `http://web:8080`:

```yaml
  my-tracker-source:
    image: enc0re-local:0.1.0-ext       # or the extension's own image
    entrypoint: ["sh", "-c", "while true; do my-tracker-source; sleep 600; done"]
    environment:
      MY_TRACKER_CORE_URL: http://web:8080
    env_file: my-tracker.env              # its token and tracker credentials (below)
    depends_on:
      web: {condition: service_healthy}   # web answers once its migrations ran
    restart: unless-stopped
```

The token comes from **Releases → Sources** (`MY_TRACKER_SOURCE_TOKEN=cs_…`). `compose.yaml` hands the whole of `.env` to `web` and `worker`, so tracker credentials kept there reach Enc0re's own containers too. Keep a source's token and tracker credentials in a file of their own instead (mode 600, out of version control), read only by the source: `env_file: my-tracker.env` on its service. A consumer's settings do belong in `.env`, since it runs inside the worker. A pass that fails (Enc0re restarting, a network error) exits non-zero; the loop tries again at its next round.

## Pinning versions

Pin the extension's version as you pin Enc0re's. The contract versions are what tie the two together: `GET /api/version` lists the ones a running core supports, and the extension's registration says which it was written for.
