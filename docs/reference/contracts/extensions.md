# Extension registration 1.0

An extension is a Python package installed next to the core that provides one or more capabilities: a **release source** (`release-source.md`) or a **completion consumer** (`completion-event.md`). Extensions are trusted server software: install only ones you trust, and keep their credentials in deployment secrets.

From completion consumer contract 2.0 a consumer is its own process and doesn't register here: an admin adds it under **Releases → Deliveries** ([completion-event.md](completion-event.md#registering)). The `completion_consumer` capability below is for contract 1.x, which the Python core called in process.

## Registering

An extension declares itself through **one entry point** in the group `enc0re.extensions`. The entry point's name is the extension's **stable ID**; its value is a plain dict (or a function with no arguments that returns one). Nothing needs to be imported from the core.

```toml
# pyproject.toml
[project.entry-points."enc0re.extensions"]
my-tracker = "my_tracker:EXTENSION"
```

```python
# my_tracker/__init__.py: keep this module light; the core imports it to read the dict.
EXTENSION = {
    "contract": "1.0",              # this registration format
    "id": "my-tracker",             # optional; must equal the entry point name
    "name": "My tracker",           # shown to operators
    "capabilities": {
        "release_source": {"contract": "1.0"},
        "completion_consumer": {
            "contract": "1.0",
            "deliver": "my_tracker.consumer:deliver",
        },
    },
    "config": [
        {"name": "MY_TRACKER_API_KEY", "type": "string", "secret": True, "required": True,
         "description": "API key for posting to the tracker."},
        {"name": "MY_TRACKER_URL", "type": "url", "required": True},
    ],
}
```

| Key | Meaning |
| --- | --- |
| `contract` | Version of this registration format, `MAJOR.MINOR`. Required. |
| `id` | Lowercase letters, digits, `.`, `_`, `-`; starts with a letter; at most 64 characters. The entry point name is the ID; `id` is only a cross-check. Never change it: the core keys delivery state on it. |
| `name` | Display name. Defaults to the ID. |
| `capabilities` | At least one of `release_source` and `completion_consumer`. Each has `contract`, the version of that capability's contract the extension was written against. A `completion_consumer` also names its `deliver` function as `module:function` and may list the `events` it receives (default `claim.completed`; see [completion-event.md](completion-event.md#choosing-events)). A release source runs as its own process and talks to the core over HTTP, so it names nothing to load. |
| `config` | The environment variables the extension reads: `name` (upper case), `type` (`string`, `int`, `bool`, `path`, `url`), `secret`, `required`, `description`. |

The extension's version is its distribution's version.

## Enabling

The core loads only the extensions the operator lists by ID:

```sh
ENC0RE_EXTENSIONS=my-tracker,reference
```

Installed but unlisted extensions are never loaded by the web server or the worker. A completion consumer's name (on **Releases → Deliveries**) is its extension ID.

- `enc0re extensions` lists every installed extension: version, enabled or not, capabilities with their contract versions, each setting as set or not set (values are never printed), problems and warnings. It imports each registration module to read it.
- `enc0re check` checks the enabled ones and exits non-zero if one is not installed, installed twice, has an invalid registration, needs a contract version this core does not support, cannot find its `deliver` module, names an event type it can't receive, or has a required setting unset or a setting of the wrong type. `enc0re web` and `enc0re worker` run the same check before migrating, so an incompatible upgrade stops before touching the database.
- `GET /api/version` lists the contract versions a running core supports.

## Compatibility

Contract versions are `MAJOR.MINOR` and are separate from the core's own version.

- **Minor versions are additive**: new optional fields, new event fields, new capabilities. An extension written for `1.0` works with a core that supports `1.1`. An extension written for `1.1` needs a core that supports `1.1` or a later `1.x`.
- **Major versions break**: a removed or renamed field, a changed meaning, a changed signature. An extension written for `1.x` does not work with `2.x` alone.
- The core can support several majors at once; `GET /api/version` lists them.

## Deprecation policy

- When a core release adds a new contract major, the previous major stays supported, unchanged, for **at least 12 months and until the next core major release**, whichever is later.
- During that time the old major is listed as deprecated in `CHANGELOG.md`, and `enc0re check` prints a warning (not an error) for every enabled extension that still uses it.
- Dropping a contract major is a breaking change of the core and only happens in a core major release.
- Event payloads follow the same rule: a new payload `version` ships under a new completion consumer contract major, and the old payload keeps being delivered to extensions on the old major while it is supported.

## What belongs to whom

- **The core owns** claims, releases, sightings, the event schema and its own database tables. Those tables are not an interface: extensions never read or write them, and they change between versions without notice. Extensions use the HTTP release source API and the events they receive.
- **An extension owns** its settings (the environment variables it declares), its credentials, and any storage it needs: its own files, its own database, or its own schema (name it after the extension ID, e.g. `ext_my_tracker`) with its own migrations. The core never touches them, and a core backup does not include them.
- Keep secrets out of event payloads, sighting fields and logs.
