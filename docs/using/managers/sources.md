# Release sources

Release sources are the adapters that feed Enc0re what their trackers show. A manager registers them; the adapters themselves are written outside Enc0re (see [the extension guides](../../extensions/index.md) — nothing in this page is tracker-specific).

## Add a source

**Releases → Sources** (`/releases/sources`), staff view:

1. **Add a source** with a **name** (its short ID, used in sightings and events) and a **label** (the display name), and pick its **mode** (below).
2. Copy the **ingest token** — it is shown **once**, and the core stores only its SHA-256. Hand it to whoever runs the adapter.
3. Run the adapter with that token against your Enc0re's address ([deploying a source](../../extensions/deploying.md)).

Creating sources, rotating tokens and deleting are **admin-only**; managers see the list, modes and health.

## Modes

The mode decides what a source's sightings do — set per source, changeable anytime:

| Mode | Sightings |
| --- | --- |
| **trusted** | Matched sightings can complete claims, as usual. |
| **review** | Every sighting waits in the [review queue](review.md) for a manager's confirmation; a confirmed sighting then matches as if trusted. Moving a source out of review re-matches its waiting sightings under the new mode. |
| **observe** | For cross-posts and archives: sightings record (or join) releases — they count as existing releases — but never complete a claim and never go to review. |

A disabled source's waiting sightings are matched as `review` if the source was trusted. Disabling a source stops nothing retroactively; its token keeps working for `GET /source` (reporting `"enabled": false`) but submissions get `403`.

## Rotate, disable, delete

- **Rotate the token** when it leaks or changes hands: the old token stops working immediately, the new one is shown once. Admin-only.
- **Disable / re-enable** a source without deleting its history. Sightings and releases it recorded stay.
- **Delete** (admin-only) removes the source from the list.

## What a source sends

Sightings (release name, publication time with offset, IDs, evidence), withdrawals of deleted items, and optionally tracker requests — all over the [release source contract](../../reference/contracts/release-source.md), which adapters check against with the [test kit](../../extensions/testing.md). How the core matches what arrives is [explained in concepts](../concepts.md#sightings-releases-and-matching).