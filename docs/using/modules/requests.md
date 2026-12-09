# Requests

Tracker requests are what tracker users asked for — often with a reward in the tracker's bonus currency, sometimes aimed at one internal group. A release source forwards the ones that are the group's; Enc0re matches each to a title, season and variant and shows them to members. The module **activates itself** when a source starts sending requests — there's no toggle for the feature itself.

## For members

- **Requests** (`/requests`) lists them: **open** ones first (the tracker says open and Enc0re has found no matching release), then filled and pending. Each shows its reward, who in the group claimed the unit, and a **Requested** badge appears in Browse, Suggestions and on title pages for what's asked.
- Claiming the unit is the answer: when a matching release appears, the request stops being open on its own. A request never creates or completes a claim — it's information, not work assignment.

## For staff

**Releases → Unmatched requests** (`/releases/requests`) holds what the matcher couldn't place — no usable ID, unknown season, a scope or variant the group doesn't have. Managers **set the title/season** or **dismiss** each ([review queue](../managers/review.md)). A dismissed request returns if the tracker changes it.

## Settings

**Settings → Requests** (Admin) controls the **open requests strip**: the five best open requests shown on the home page, on by default. It shows only while a request is open; the Requests page and the Requested badge stay either way.

## For adapter authors

Sources send requests with `POST /api/ingest/v1/requests` — same batch, replay and withdrawal rules as sightings (`GET /request-items`, `POST /request-withdrawals` for removals). Fields, the reward shape, and how the core matches a request to a title are in the [release source contract's Requests section](../../reference/contracts/release-source.md#requests). Your own tools can read them over the [read API's `/requests` endpoint](../../reference/contracts/read-api.md).