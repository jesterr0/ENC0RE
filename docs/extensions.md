# Writing and installing extensions

An extension connects Enc0re to the outside world. It is a Python distribution of its own, versioned on its own, that does one or both of:

- **Release source:** reads a tracker and tells Enc0re which releases it saw, over HTTP. Enc0re decides what each sighting means; a matching season pack completes the claim.
- **Completion consumer:** reacts when a claim completes (post to a tracker, update a credit sheet) and, if it asks, when one is created, canceled, expired or renewed. The worker calls it with an event.

The reference adapter in [`adapters/reference/`](../adapters/reference/) does both, with the standard library only, and is the worked example throughout. The rules are in the contracts; this page is how to apply them:

| Contract | Version |
| --- | --- |
| [Release source](contracts/release-source.md) | 1.4 |
| [Completion consumer](contracts/completion-event.md) | 1.6 |
| [Extension registration](contracts/extensions.md) (also the compatibility and deprecation policy) | 1.0 |

These are the newest versions. A core keeps accepting the older minor versions of a major, so the examples below that say `1.0` still work; each contract lists what every minor version added.

An extension never imports Enc0re, reads its tables, or shares its database. Enc0re's tables change between versions without notice; the contracts don't.

## Registering

Every extension declares itself with one entry point in the group `enc0re.extensions`. The name is its stable ID; the value is a plain dict in a module that imports nothing heavy:

```toml
# pyproject.toml
[project.entry-points."enc0re.extensions"]
my-tracker = "my_tracker:EXTENSION"
```

```python
# my_tracker/__init__.py
EXTENSION = {
    "contract": "1.0",
    "name": "My Tracker",
    "capabilities": {
        "release_source": {"contract": "1.0"},
        "completion_consumer": {"contract": "1.0", "deliver": "my_tracker.consumer:deliver"},
    },
    "config": [
        {"name": "MY_TRACKER_API_KEY", "type": "string", "secret": True, "required": True,
         "description": "API key for posting completions."},
    ],
}
```

List every environment variable the extension reads in `config`. `enc0re extensions` shows them (never the values of secret ones) and `enc0re check` refuses to start when a required one is unset. Give them a prefix of your own (`MY_TRACKER_…`) so they can't clash with Enc0re's `ENC0RE_…` variables or another extension's. (The reference adapter ships with Enc0re and uses `ENC0RE_URL`, `ENC0RE_SOURCE_TOKEN` and `ENC0RE_REFERENCE_EVENTS_FILE`; the core never uses those names, and a test checks it.)

## A release source

A release source runs as its own process, anywhere that can reach Enc0re over HTTP. A manager adds a source under **Releases → Sources**, picks its mode (trusted: completes claims; review: a manager confirms each release; observe only: records releases, never completes a claim), and gives you its token once.

One pass of a polling source:

1. `GET /api/ingest/v1/source` with `Authorization: Bearer <token>`. Read `checkpoint` (where you stopped) and `contracts` (send the highest version you know that is listed).
2. Fetch what the tracker has after the checkpoint, in a stable order.
3. Map each item to a sighting: the tracker's item ID, the release name exactly as shown, the publication time **with its offset**, the link, TMDb (or IMDb) IDs, and evidence the tracker knows better than the name (season pack or episode, season number, resolution).
4. `POST /api/ingest/v1/sightings` in batches of up to 500 (and 2 MB), each carrying the checkpoint to resume after that batch. The checkpoint is stored with the batch, so it only moves when the batch is stored.
5. Wait, and repeat.

What makes a source safe to restart and replay:

- **Build sightings only from the tracker's data.** The same item must produce the same sighting every time; never stamp the current time. A replay then changes nothing.
- **Never move your own cursor ahead of the core.** Keep it in the core's checkpoint, or save it locally only after a `200`.
- **On a network error or a `5xx`, send the same batch again.** Nothing is guaranteed stored, and a repeat is harmless.
- **On a `4xx`, stop and report it** (exit non-zero, log it). `401` bad token, `403` source disabled, `422` a contract version or a sighting the core refuses (`errors` says which field of which sighting). Retrying won't help.
- **Send `published_at` with the tracker's true offset or in UTC.** It decides whether a release came after the claim.

The reference source is [`adapters/reference/src/enc0re_reference_adapter/source.py`](../adapters/reference/src/enc0re_reference_adapter/source.py): `to_sighting` maps an item, `run` does one pass.

## A completion consumer

A consumer runs inside the worker. The worker calls `deliver(event)` for each completion. To hear about other claim changes too, register with contract 1.1 and list them, e.g. `"events": ["claim.completed", "claim.created", "claim.canceled"]` (marking a tracker request as being worked on when a member claims it, and clearing the mark when they cancel); the [contract](contracts/completion-event.md#choosing-events-11) has every type and its fields. Switch on `event["type"]`:

```python
def deliver(event: dict) -> None:
    if already_done(event["event_id"]):
        return
    if event["type"] == "claim.completed":
        post_to_tracker(event["claim"], event["release"], timeout=10)
    elif event["type"] == "claim.created":
        mark_request_in_progress(event["claim"], timeout=10)
    remember(event["event_id"])
```

- **Return** when it is done; **raise** to have it retried (from 30 seconds, doubling up to 6 hours, 20 attempts; then managers see it as failed and can retry it under **Releases → Deliveries**).
- **Deduplicate on `event_id`.** Delivery is at least once.
- **Be quick and set timeouts.** The worker delivers between its other jobs, so a consumer that hangs delays matching.
- **Ignore fields you don't know.** Later core releases may add some.
- Keep your state in your own storage: a file, your own database, or your own schema named after your extension (`ext_my_tracker`). Not in Enc0re's tables.

The reference consumer is [`adapters/reference/src/enc0re_reference_adapter/consumer.py`](../adapters/reference/src/enc0re_reference_adapter/consumer.py).

## Testing

The adapter test kit in [`adapters/testkit/`](../adapters/testkit/) checks an extension against the contracts without installing Enc0re. It runs your source against a fake core (valid batches, a second pass that changes nothing, resuming from the checkpoint, replay, recovery after a failed request, reporting refusals, the registration) and calls your consumer with sample events. Its [README](../adapters/testkit/README.md) shows the few lines of pytest it needs; [`adapters/reference/tests/test_contract.py`](../adapters/reference/tests/test_contract.py) is the example.

## Installing into an installation

### A consumer (and the registration)

Consumers and registrations are read inside Enc0re's image, so install the extension into a derived image. Next to `compose.yaml`:

```dockerfile
# Dockerfile.extensions
# The image your installation runs: a published release, or enc0re:local
# when you build Enc0re from the checkout (docs/install.md, step 2).
ARG ENC0RE_IMAGE=ghcr.io/jesterr0/enc0re:0.1.0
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
    build: {context: ., dockerfile: Dockerfile.extensions}
  worker:
    image: enc0re-local:0.1.0-ext
    build: {context: ., dockerfile: Dockerfile.extensions}
    volumes:
      - enc0re_ext:/data/ext   # the extension's own files

volumes:
  enc0re_ext:
```

A consumer runs in the worker as the unprivileged `enc0re` user, which can write only to `/data/media` (Enc0re's uploads; served to anyone, so not for an extension's state) and `/data/ext`. Keep the extension's files under `/data/ext` on a volume, as above, so they survive a rebuild; a consumer that remembers delivered event IDs in a file would otherwise forget them and post again. Back that volume up along with Enc0re ([install.md, Backups](install.md#backups)), e.g. `docker compose exec -T worker tar -C /data/ext -cf - . > "$B/ext.tar"`.

In `.env`, add the file to `COMPOSE_FILE` (keep any others already there), enable the extension and set its settings:

```sh
COMPOSE_FILE=compose.yaml:compose.extensions.yaml
ENC0RE_EXTENSIONS=my-tracker
MY_TRACKER_API_KEY=...
MY_TRACKER_STATE_FILE=/data/ext/my-tracker.json
```

Then `docker compose build && docker compose up -d`, and check with `docker compose exec web enc0re extensions`. When you upgrade Enc0re, change `ENC0RE_IMAGE` (in `.env` and in `Dockerfile.extensions`) and the image tag, and rebuild.

When the base is `enc0re:local`, the build must use Docker's own builder: a `docker-container` buildx builder (`docker buildx ls` marks the current one with `*`) can't see local images and fails with `pull access denied … enc0re:local`. With `compose.extensions.yaml` in `COMPOSE_FILE`, `docker compose build` builds only the derived image, so build the base first:

```sh
BUILDX_BUILDER=default docker build -t enc0re:local .
BUILDX_BUILDER=default docker compose build
```

### A release source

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

Pin the extension's version as you pin Enc0re's. The contract versions are what tie the two together: `GET /api/version` lists the ones a running core supports, and the extension's registration says which it was written for.

## Group-specific web apps

A group can run an IRC dashboard or another custom UI as a separate web service with its own hostname on the same reverse proxy as Enc0re. Enc0re's extension registration covers backend capabilities. The separate app owns its routes, pages and access checks, including sign-in for private pages. If it needs Enc0re data, call the documented APIs from its server using the credentials for that API. [Read API](contracts/read-api.md) · [Release source API](contracts/release-source.md)
