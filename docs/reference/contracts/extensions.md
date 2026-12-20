# Compatibility and deprecation

An extension connects Enc0re to the outside world: a **release source** ([release-source.md](release-source.md)) or a **completion consumer** ([completion-event.md](completion-event.md)). Each runs as its own process and talks to the core over HTTP with a token an admin gives it: a source from **Releases → Sources**, a consumer from **Releases → Deliveries**. Nothing is installed into the core. Extensions are still trusted with the group's data: run only ones you trust, and keep their tokens and credentials in deployment secrets.

Until core 0.4 an extension also declared itself to the core through a Python entry point (registration 1.0), and the Python core called contract 1.x consumers in process. The Rust core loads nothing in process, so there is no registration any more.

## Compatibility

Contract versions are `MAJOR.MINOR` and are separate from the core's own version.

- **Minor versions are additive**: new optional fields, new event fields, new capabilities. An extension written for `1.0` works with a core that supports `1.1`. An extension written for `1.1` needs a core that supports `1.1` or a later `1.x`.
- **Major versions break**: a removed or renamed field, a changed meaning, a changed signature. An extension written for `1.x` does not work with `2.x` alone.
- The core can support several majors at once; `GET /api/version` lists them.

## Deprecation policy

- When a core release adds a new contract major, the previous major stays supported, unchanged, for **at least 12 months and until the next core major release**, whichever is later.
- During that time the old major is listed as deprecated in `CHANGELOG.md`.
- Dropping a contract major is a breaking change of the core and only happens in a core major release.
- Event payloads follow the same rule: a new payload `version` ships under a new completion consumer contract major, and the old payload keeps being delivered to extensions on the old major while it is supported.
- These rules bind from core 1.0.0. Before that the core tries to keep them, but core 0.4 dropped completion consumer contract 1.x and registration 1.0 at once, without the 12 months: a consumer called in process can't exist in a core that loads no Python. Release source contract 1.x and read API v1 were not affected.

## What belongs to whom

- **The core owns** claims, releases, sightings, the event schema and its own database tables. Those tables are not an interface: extensions never read or write them, and they change between versions without notice. Extensions use the HTTP release source API and the events they receive.
- **An extension owns** its settings (its own environment variables, with a prefix of its own such as `MY_TRACKER_…` so they can't clash with Enc0re's `ENC0RE_…`), its credentials, and any storage it needs: its own files, its own database, or its own schema (name it after the extension ID, e.g. `ext_my_tracker`) with its own migrations. The core never touches them, and a core backup does not include them.
- Keep secrets out of event payloads, sighting fields and logs.
