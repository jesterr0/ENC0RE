# Scope: withdrawn sightings

Status: **approved** 2026-12-04 (owner took decisions 1, 2 and 4 as recommended; decision 3: a 30% threshold, applied by the adapter before it sends anything and by the core as a backstop).

## Problem

A release source can add and update sightings, but it can't say "this item is gone". When a tracker deletes a torrent (a bad encode pulled, a duplicate removed, a rule break), Enc0re keeps the sighting, and its release keeps counting: Browse and Suggestions treat the work as done, the claim form warns about an existing release, `/releases` lists it and the stats page counts it. A group whose claims site should mirror its home tracker one to one has no way to keep it in step.

## Proposal

**Withdrawing.** A source withdraws sightings by their `source_item_id`. A withdrawn sighting is kept (history, audit, the claim's completion evidence) and marked `withdrawn_at`; it is no longer "live". Sending the same item again in a normal batch brings it back (a torrent restored, or re-uploaded under the same ID): `withdrawn_at` is cleared and the sighting is matched again like an updated one.

**What a withdrawal changes.**
- **Releases:** a release counts only while at least one of its sightings is live (decision 1). A release whose last live sighting is withdrawn stops counting for Browse, Suggestions, the existing-release rule, `/releases`, the read API's releases and the stats page; the row is kept, so a later sighting of the same name joins it again.
- **Completed claims:** stay completed (decision 2). The contract already says a completion is never undone by a later change; the claim's history gets an entry "release withdrawn from {source}" so members and managers can see it, and the manager can still cancel or re-open by hand if needed.
- **Review queue:** a withdrawn sighting that was waiting for review (unresolved) leaves the queue; one still pending is not matched.
- **Releases list for managers:** a withdrawn sighting shows as "withdrawn" on the release's seen-on badges (struck through) until no live sighting is left, after which the release is hidden.

**Contract: release source 1.3** (additive, a 1.2 adapter needs no change).
- `GET /api/ingest/v1/items?cursor=&limit=` (up to 5,000 a page): the source's live `source_item_id`s in a stable order, with `next_cursor`. An adapter that has just walked the whole tracker diffs against this.
- `POST /api/ingest/v1/withdrawals` `{"contract": "1.3", "source_item_ids": [...]}` (1 to 500): withdraws them. Unknown or already-withdrawn IDs are counted, not errors, so a replay is safe. Response `{"contract", "withdrawn", "unknown", "already_withdrawn"}`. Same auth, size limits and error shapes as batches; a disabled source gets 403.
- A batch that includes a withdrawn item restores it (`updated`).

**Safety.** The adapter decides what is gone; the core can't tell a deleted torrent from an incomplete crawl. The contract says to withdraw only after a sweep that reached the end of the tracker's listing. An adapter should skip a sweep whose item count is 30% or more below the source's live count. As a backstop, a single withdrawal call that would remove 30% or more of a source's live sightings is refused with `409 mass_withdrawal` unless it carries `"force": true` (decision 3).

**Storage.** Migration `0015`: `sighting.withdrawn_at` (timestamptz NULL) and a partial index on live sightings per source. "Release counts" becomes "has a live sighting"; the queries that read `release` today (browse/suggestions existence, claim check, `/releases`, read API, stats) gain that condition through one helper.

**Events.** None in this gap. A `release.withdrawn` event for consumers can follow if someone needs it.

## Decisions (owner)

1. **A release with no live sightings stops counting.** *(Recommended.)* That is what "1:1 with the tracker" means. Alternative: the release always counts once seen, and withdrawal only marks the sighting.
2. **A completed claim stays completed** when its release is withdrawn, with a history entry. *(Recommended.)* Re-opening automatically could hand someone back work they already finished (a torrent pulled for a minor fix and re-uploaded minutes later). Alternative: re-open the claim to active.
3. **Mass-withdrawal guard:** refuse a call that withdraws 30% or more of a source's live sightings without `force`. The adapter skips incomplete sweeps, and the core checks the threshold as a backstop against an adapter bug or a tracker outage returning an empty listing.
4. **Withdrawn, not deleted:** keep the sighting row with `withdrawn_at`. *(Recommended.)* The completion evidence and history stay intact, and a restore is a one-field change. Alternative: delete the row.

## Out of scope

- Events for consumers (`release.withdrawn`).
- A manager action to withdraw or restore a sighting by hand (managers can still dismiss).
- Withdrawing through the Python transport (`enc0re.ingest`) only; HTTP and Python share one implementation as for batches, so it comes along, but the test kit checks HTTP only.
- Automatic re-opening of claims.

## Tests

- **Contract:** withdraw known, unknown and already-withdrawn IDs (counts); replay is safe; a batch restores a withdrawn item and re-matches it; 401, 403 (disabled), 413, 422 (`unsupported_contract`, `invalid_batch` for 0 or 501 IDs); `items` pages are stable and list only live items.
- **Release counting:** a release with one sighting withdrawn disappears from Browse "has", Suggestions, the existing-release check, `/releases`, the read API and stats; with two sources, withdrawing one keeps it counting.
- **Claims:** a completed claim stays completed, gains the history entry; a withdrawn unresolved sighting leaves the review queue.
- **Guard:** 409 `mass_withdrawal` at 30% or more of live sightings, accepted with `force`; 29% passes.
- **Test kit:** the fake core supports `items` and `withdrawals`, and a check that an adapter only withdraws after a complete sweep is out of scope (adapter-specific).

## Estimate

1–1.5 days: half a day for the column, helper, endpoints and contract doc; half a day for the release-counting call sites and tests; a few hours for the test kit and the review queue/badge display.
