# Scope: personal API tokens and read API v1

Status: **built** 2026-12-03 (approved in outline by the owner). Contract: `docs/contracts/read-api.md`.

**What differed from the proposal below:**
- `GET /api/v1/releases` is **not** in 1.0: the members' releases list it returns arrives with observe-only sources, and the endpoint is added then as read API 1.1. Likewise member labels and contribution standing are not on `/me` yet; each module adds its field as a minor version.
- `/me` returns `id`, `username`, `role`, `member_since` and `group.name`.
- `/titles/...` returns `works`: one entry per season and variant with `state` (`open` / `claimed` / `released`, released winning as on Browse), `released`, and the active `claim`; plus `seasons`, `variants`, `releases`. Claim history and events stay on the browser's title page.
- Revoking deletes the token's row, so reactivating a deactivated member does not bring tokens back. `last_used_at` is written at most once a minute.
- A valid token does not reset the per-address failure count (it is shared with logins, so one member's token must not reset the limit for password guessing).
- Errors carry `{"code", "message"}`: `token_required`, `invalid_token`, `rate_limited`, `not_found`.

## Problem

Members' own tools (an uploader plugin, scripts) need to check that the person running them is a member in good standing, and sometimes read releases or their claims. Enc0re only has browser sessions (cookie + CSRF) and source tokens for adapters. Owner, 2026-12-03: a core API key per member is enough to validate.

## Proposal

**Tokens**

- Account → API tokens: a member creates a named token (up to 5), sees it once, sees each token's created and last-used time, and revokes it. Managers see members' tokens (names and dates only) and can revoke them; deactivating a member revokes all.
- Format `pt_` + 32 random bytes (base64url). Only the SHA-256 is stored, like sessions and source tokens.
- Read-only. A token can't change claims, settings or members. Writes stay browser-only for now.
- Sent as `Authorization: Bearer pt_…`. Accepted on `/api/v1/*` only; never on the cookie API, never for source ingest. No CSRF needed (no cookie).
- Failed bearer attempts count toward the existing per-client failure limit.

**Read API v1** (versioned, documented in `docs/contracts/read-api.md`, same compatibility policy as the other contracts):

| Endpoint | Returns |
| --- | --- |
| `GET /api/v1/me` | `200` with username, role, member labels (when present), contribution standing (when the module is on); `401` for a missing, revoked or deactivated token. This is the "is this a member" check. |
| `GET /api/v1/claims` | The token owner's claims, filter by state; paginated. |
| `GET /api/v1/releases` | The members' releases list (observe-only sources) with the same filters. |
| `GET /api/v1/titles/{media_type}/{tmdb_id}` | Title, seasons, variants with availability and active claims (what the title page shows). |

## Out of scope

Write endpoints, OAuth, per-token scopes beyond read-only, tokens for managers' admin actions.

## Tests

Token shown once; hash only at rest; revoke and deactivate take effect on the next request; bearer rejected outside `/api/v1`; cookie rejected on `/api/v1` (one auth per surface); failure limit; each endpoint's output for member, manager, revoked, anonymous; pagination totals.

## Estimate

3–4 days.
