# Account

Your account page (`/account`) holds everything personal: avatar, appearance, two-factor login and API tokens.

## Profile and appearance

- **Avatar**: upload your own; shown next to your username wherever members appear.
- **Theme and color scheme**: pick the site theme and light/dark.
- **Seasonal effects**: when the group turns on snow, untick **Show seasonal effects, like snow** to hide it for yourself, on every device. Snow never shows if your device asks for reduced motion.
- **Personal CSS**: your own stylesheet, on top of the group's — within the limits the group's [theming policy](../../operating/theming.md) sets.

## Two-factor login

Two-factor login adds a one-time code from an authenticator app (TOTP) to sign-in. The group's policy decides who must use it — off, staff only, or everyone ([group settings](../managers/settings.md)); you can turn it on any time.

To set it up: **Account → Two-factor login**, scan the QR code (or enter the key) with your authenticator app, and confirm a code. Until a member the policy applies to has enrolled, the app only lets them set two-factor up (and sign out) — the rest is locked.

If you lose your authenticator, an Admin can reset it from **Manage → Members** (which turns two-factor off and signs you out everywhere), or an operator can run `enc0re reset-two-factor NAME` ([CLI reference](../../reference/cli.md)).

## Forgotten password

On the sign-in page, choose **Forgot your password?** and enter your username. Nothing is emailed: the request goes to the group's Admins, who see it on **Manage → Members** and send you a one-time reset link (`/reset/<token>`) themselves, through the group's usual channels. The page answers the same whether or not the username exists, and each address can send 5 requests an hour.

Asking again doesn't move you up the queue. Signing in or receiving a link closes the request. Setting a new password with the link signs you out everywhere; if you have two-factor login on, you still enter a code.

## API tokens

Personal API tokens let your own tools — uploader plugins, scripts, bots — read Enc0re as you, over the stable [read API](../../reference/contracts/read-api.md).

- Create up to five tokens on **Account → API tokens**. Each is shown **once** (`pt_` followed by 43 characters); the core stores only a hash.
- Send one as `Authorization: Bearer pt_…` to the `/api/v1/` endpoints. A token is read-only unless you create it with **Read and write** access (see below), and is only accepted there — never for the browser session, and never the same as a release source's token.
- Wrong tokens share a per-address rate limit (10 tries per 15 minutes → `429`).

What a **read and write** token can also change (it acts as you, for your own things only):

- Checklists: create a list, rename it, add items, edit or check off items, delete items. Deleting a list and sharing it stay in the browser.
- Claims: `POST /api/v1/claims` to claim, and `/claims/{id}/renew` and `/claims/{id}/cancel` on your own claims. A manager's token still touches only that manager's own claims.

Give a token write access only to a tool that needs it. If a token leaks, revoke it here.

What you can read:

| Endpoint | Gives your tools |
| --- | --- |
| `GET /api/v1/me` | Your member record: username, role, group, contribution snapshot, labels. A `200` means the token works and your account is active. |
| `GET /api/v1/claims` | Your claims, newest first, by state (active/completed/canceled/expired), with completion info. |
| `GET /api/v1/titles/{media_type}/{tmdb_id}` | What the title page shows: seasons, variants, per-work state, releases, blocks. |
| `GET /api/v1/releases` | The group's releases with the sources they were seen on; filter by title, variant, seen-on sources. |
| `GET /api/v1/tools` | The group's tools and whether you acknowledged the latest release (404 when the Tools module is off). |
| `GET /api/v1/lists`, `GET /api/v1/lists/{id}`, `…/export` | The checklists you can open, with items; a list as Markdown. |
| `GET /api/v1/claims/check` | Whether you could claim a work right now, and why not. |
| `GET /api/v1/requests` | Tracker requests from sources, open first, with rewards and who claimed them. |

Errors are `{"detail": {"code", "message"}}` with stable codes (`token_required`, `invalid_token`, `rate_limited`, `not_found`, `module_disabled`). The full field-by-field reference is the [read API contract](../../reference/contracts/read-api.md).