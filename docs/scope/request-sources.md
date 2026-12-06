# Scope: request sources

Status: **built** 2026-12-05 in four parts (contract and storage, matching, interface, event and read API). Approved 2026-12-05: the owner took all 8 decisions as recommended.

## Problem

Trackers let users ask for a release ("requests"), often with a reward in the tracker's bonus currency, and some trackers let a requester aim a request at one internal group. Those requests are the clearest signal of what to encode next, but Enc0re can't see them: members check the tracker by hand, Browse and Suggestions can't point at requested work, and nobody is told when a new request arrives.

## Proposal

**Same source, new endpoints (release source contract 1.4, additive).** A release source's token may also send requests; a 1.3 adapter needs no change. One process can poll a tracker's torrents and its requests with one token (decision 1).

- `POST /api/ingest/v1/requests` `{"contract": "1.4", "requests": [...]}`, 1 to 500 a batch, same auth, limits, error shapes, replay rules and `created` / `updated` / `unchanged` counts as sighting batches. One request:
  - `source_item_id` (the tracker's request ID), `name` (the request title as the tracker shows it), `url`, `requested_at`
  - `external_ids` and `evidence` as for sightings (`scope`, `season`, `resolution`, `dynamic_range`, `cut`, `extra`, `attributes`); the default parser fills in what's missing from `name`
  - `status`: `open`, `pending` (a fill submitted, waiting for the tracker's approval) or `filled`, as the tracker says (decision 2)
  - optional `claimed_on_tracker` (bool), `reward` `{"amount": 125000, "unit": "BON"}`
  - Nothing about the requester (no username, no description): Enc0re doesn't need it and shouldn't store it.
- `GET /api/ingest/v1/request-items` and `POST /api/ingest/v1/request-withdrawals`: the same diff-and-withdraw pair as withdrawn sightings use, for requests deleted on the tracker or no longer aimed at the group (decision 6).
- The adapter decides which requests are the group's (e.g. a tracker filter on the internal group). Requests carry no release group tag; the core's group-tag check doesn't apply.

**Matching (worker).** A request goes through the same steps as a sighting up to the variant: media identity (TMDb ID, else IMDb ID through the catalog), scope, then the variant (decision 3):
- one variant fits → the request is for that variant (and its cut/extra, if named);
- nothing about the variant is known (a bare "Movie 2010") or several fit → the request is for the title or season as a whole;
- an episode request counts for its season, marked with the episode;
- no catalog title, conflicting IDs, several seasons, or a scope the group doesn't claim → **review** (decision 5).

**Fulfilled.** A request is done when the tracker says `filled`, or when a release that counts (see withdrawn sightings) is recorded on its unit (its variant, if it has one) and was published after the request, minus the matching tolerance. Enc0re records the first such release on the request once (`fulfilled_release_id`, `fulfilled_at`); if that release stops counting (withdrawn), the mark is cleared and the next matching release can set it again. `pending` is not open: someone has already filled it. So a request is **open** while the tracker says `open` and Enc0re has found no release for it.

**Where members see it** (decision 4):
- **Requests** page for every member: open requests first, highest reward then oldest; filters status (open, pending, filled), source, type; each row links to the tracker, the title page and the variant, and shows "claimed on tracker", the reward, its age and, if someone in the group has an active claim on that unit, the claimer. The nav link shows the open count.
- **Browse** and **Suggestions**: a **Requested** badge on a title or season with an open request (its reward in the tooltip) and a **Requested only** filter.
- **Title page**: the open and recent requests for the title, per season and variant.
- **Claim dialog**: "Requested on {source} (reward)" next to a requested variant.
- Optional **Open requests** strip above Browse (the top 5, like the News strip), on by default, a setting to hide it.

**Managers.** Unmatched requests show in the review queue next to sightings (**Releases → Review**, a "Requests" tab): **Set title** (TMDb ID, season) or **Dismiss**. Dismissed requests stay dismissed until the tracker changes them. Activity log entries for both.

**Events** (completion consumer contract 1.5, opt-in per consumer, decision 7): `request.opened`, once when a request is first seen open (and again if it reopens), with name, URL, reward, the matched title and variant when known, so a chat announcer can post it. Nothing for updates or fills.

**Read API 1.7** (decision 8): `GET /api/v1/requests` (open by default; `status=` filter), the same fields as the Requests page.

**Storage.** Migration `0016`: `request` (source, item ID, name, URL, requested_at, status, claimed_on_tracker, reward amount and unit, external IDs, evidence, parsed, match status/reason/detail, matched unit: media type, TMDb ID, season, episode, variant key (null for "any"), fulfilled release and time, withdrawn_at, dismissed_at, timestamps), unique `(source_id, source_item_id)`; indexes on the unit and on open status.

**Requests never touch claims.** They don't create, change, block or complete one (PROJECT_PLAN).

## Decisions (owner)

1. **One source, one token, contract 1.4** for both releases and requests. *(Recommended.)* A tracker's adapter already holds the token, the HTTP client and the checkpoint machinery; a request-only adapter just never sends sightings. Alternative: a separate "request source" kind with its own token and contract.
2. **The tracker's status is the authority, and a matching release also closes a request.** *(Recommended.)* The tracker knows when a fill was approved (and `pending` before that); Enc0re's own match covers trackers that don't report status and closes a request as soon as the group's release lands anywhere. Alternative: tracker status only, or Enc0re's match only (PROJECT_PLAN's wording).
3. **Variant from the request name; unknown or ambiguous means the whole title or season**, not review. *(Recommended.)* Request titles are typed by requesters and often say only "Movie 2010" or "Movie 2010 4K"; sending every one of those to review would bury managers. Alternative: treat ambiguous as review.
4. **A Requests page, Browse/Suggestions badges and filter, the title page, the claim dialog, plus the top-5 strip above Browse.** *(Recommended.)* The strip replaces the old home page's open-requests box. Alternative: no strip, the nav count only.
5. **Unmatched requests go to the managers' review queue** with **Set title** and **Dismiss**. *(Recommended; PROJECT_PLAN.)* They also show on the Requests page as "no title yet", still linking to the tracker, so members can see them before a manager acts.
6. **Removing requests like withdrawn sightings**, with the 30% guard applied only when a source has 20 or more live requests. *(Recommended.)* Request lists are short (dozens), so 30% of 9 is 3 requests filled and removed in one day, which isn't an outage. Alternative: the same guard as sightings at any size.
7. **`request.opened` event** for chat announcers. *(Recommended.)* An announcer extension can post each new open request to chat. Alternative: no events yet.
8. **Read API `GET /api/v1/requests`.** *(Recommended, small.)* Alternative: later.

## Out of scope

- Filling a request from Enc0re, or claiming on the tracker. Enc0re only reads.
- Requests creating claims or reserving a variant.
- A request adapter for any specific tracker in this repo; the reference adapter gets a synthetic request feed for the tests, as PROJECT_PLAN asks.
- Notifications to members.

## Tests

- **Contract:** batch create/update/unchanged and replay; every field limit; `status` values; 1.3 adapters still load and send sightings; `request-items` and `request-withdrawals` (counts, guard at 20+ live, `force`); a withdrawn request comes back when sent again.
- **Matching:** TMDb ID, IMDb through the catalog, a variant from the name, an unknown variant as "whole unit", an episode on its season, every review reason.
- **Fulfilled:** a later counting release on the unit fulfils once; an earlier release doesn't; a release of another variant doesn't (unless the request is for the whole unit); a withdrawn release clears the mark; tracker `filled` / `pending` take it out of "open".
- **UI/API:** the Requests page lists and filters; the Browse/Suggestions badge and filter; the title page; review **Set title** and **Dismiss**; the event fires once per opening; the read API.
- **Test kit:** the fake core accepts requests and withdrawals; the reference adapter's synthetic request feed passes PROJECT_PLAN's milestone 5 check (submitted, shown on the movie or season, fulfilled exactly once, unresolvable one in review, replay changes nothing).

## Estimate

About 5 days in the core: 1 for storage, the contract, ingest and the test kit; 1 for matching and fulfilment; 2 for the Requests page, badges, filters, title page and review; half a day each for the event and the read API. Then about 1 day for the group's request adapter in its own repository.
