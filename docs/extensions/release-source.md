# Build a release source

A release source reads a tracker and tells Enc0re which releases it saw. This guide walks through one, using a fictional tracker ("Example Tracker") and the [reference adapter's source](https://github.com/jesterr0/ENC0RE/blob/main/adapters/reference/src/enc0re_reference_adapter/source.py) as the worked example. Every rule it mentions is normative in the [release source contract](../reference/contracts/release-source.md); this page is the how-to.

## Before you start

- A manager adds your source under **Releases → Sources** in the app and copies its token once (it looks like `cs_…`; the core stores only its SHA-256). [How sources and their modes work](../using/managers/sources.md).
- The modes decide what your sightings do: **trusted** sightings can complete claims, **review** sightings wait for a manager's confirmation, **observe** sightings record releases but never complete anything. Your adapter behaves the same in all three; the core decides.
- Your source runs as its own process, anywhere that can reach Enc0re over HTTP. It does not run inside Enc0re and imports nothing from it.

## The polling loop

One pass of a polling source:

1. `GET /api/ingest/v1/source` with `Authorization: Bearer <token>`. Read `checkpoint` (where you stopped) and `contracts` (send the highest version you know that is listed).
2. Fetch what the tracker has after the checkpoint, in a stable order.
3. Map each item to a sighting: the tracker's item ID, the release name exactly as shown, the publication time **with its offset**, the link, TMDb (or IMDb) IDs, and evidence the tracker knows better than the name (season pack or episode, season number, resolution).
4. `POST /api/ingest/v1/sightings` in batches of up to 500 (and 2 MB), each carrying the checkpoint to resume after that batch. The checkpoint is stored with the batch, so it only moves when the batch is stored.
5. Wait, and repeat.

Send `{"contract": "1.0", "checkpoint": "...", "sightings": [...]}`. A batch is all-or-nothing: if one sighting is invalid, nothing is stored, the checkpoint does not move, and the `422` response lists every problem (`errors` says which field of which sighting, by position). Fix the mapping, resend; a `200` answers with `accepted`, `created`, `updated`, `unchanged` and the stored checkpoint.

## Map sightings from the tracker's data, not your clock

This is the rule that makes a source safe to restart and replay:

- **Build sightings only from the tracker's data.** The same item must produce the same sighting every time; never stamp the current time. A replay then changes nothing (`unchanged`).
- **Never move your own cursor ahead of the core.** Keep it in the core's checkpoint, or save it locally only after a `200`.
- **On a network error or a `5xx`, send the same batch again.** Nothing is guaranteed stored, and a repeat is harmless.
- **On a `4xx`, stop and report it** (exit non-zero, log it). `401` bad token, `403` source disabled, `422` a contract version or a sighting the core refuses. Retrying won't help; a manager has to act.
- **Send `published_at` with the tracker's true offset or in UTC.** It decides whether a release came after the claim; with the default tolerance window of 0, a wrong offset can complete or skip a claim.

The sighting fields (`source_item_id`, `raw_name`, `published_at`, `url`, `external_ids`, `evidence`) are tabled in the [contract](../reference/contracts/release-source.md#sighting). Send `evidence` for what the tracker's structured data tells you better than a name: `group`, `scope`, `season`, `resolution`, and so on. A field you send wins over the parser's reading of the name, field by field; a qualifier you don't mention means "none".

Updates are safe too: sending the same item again with changed content (a renamed release, a corrected ID) updates the stored sighting and re-matches it. A completion is never undone by a later update.

## Withdrawing items the tracker deleted

When the tracker deletes an item (a pulled encode), withdraw it, so the group's picture mirrors the tracker:

1. After a **full sweep** that reached the end of the tracker's listing, compare the sweep's IDs against `GET /api/ingest/v1/items` (paged live IDs) and withdraw what the sweep didn't see, via `POST /api/ingest/v1/withdrawals`.
2. **Skip the whole sweep** (withdraw nothing) when it found 30% or more fewer items than the source's live count; that is usually a tracker outage or a changed page layout, not deletions. The core's `409 mass_withdrawal` is a backstop for the same mistake.

A withdrawal stops the release counting; it never undoes a completion. Sending a withdrawn item again restores it. The [contract section](../reference/contracts/release-source.md#withdrawing-items) has the request and response shapes.

## Tracker requests

If the tracker has requests (often with a bonus-currency reward, sometimes aimed at one internal group), send the ones that are the group's via `POST /api/ingest/v1/requests` — the same batch, replay and withdrawal rules as sightings, with `GET /request-items` and `POST /request-withdrawals` for removals. Requests never create or complete a claim; the core matches each to a title, season and variant and shows open ones to members. Fields and matching rules: the [contract's Requests section](../reference/contracts/release-source.md#requests).

## Job heartbeats

If your source is a long-running service rather than a one-shot pass, report to `PUT /api/ingest/v1/jobs`: a heartbeat every 15 seconds from the single active runner, a run report when a job starts and finishes, and any `pending` items the response lists. Enc0re reports the source offline after 60 seconds without a heartbeat. The full protocol is the [contract's Scheduled jobs section](../reference/contracts/release-source.md#scheduled-jobs). Keep scheduled ingestion working if reporting is unavailable.

## The reference source

The [reference source](https://github.com/jesterr0/ENC0RE/blob/main/adapters/reference/src/enc0re_reference_adapter/source.py) is a complete, runnable version of the loop above, standard library only: `to_sighting` maps one tracker item, `run` does one pass against a JSON feed. Run it against a real Enc0re:

```sh
uv tool install ./adapters/reference      # or: pip install ./adapters/reference
ENC0RE_URL=http://localhost:8080 ENC0RE_SOURCE_TOKEN=cs_... \
  enc0re-reference-adapter adapters/reference/examples/feed.json
```

## Next

- [Test your source against the contracts](testing.md) with the adapter test kit.
- [Deploy it](deploying.md) as a container, cron job or systemd timer.