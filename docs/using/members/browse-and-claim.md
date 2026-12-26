# Browse and claim

Finding work and claiming it is the core loop. Everything here is for members; nothing needs staff.

## Finding titles

- **Browse** (`/browse`) lists the catalog: movies by title, TV by series, with filters for scope, availability, genre and variant — all encoded in the URL, so a filtered view is shareable. A strip of the best open tracker requests sits on top when the [Requests module](../modules/requests.md) has any.
- **Search** (the header box or `/search?q=…`) finds any title, up to 50 hits, each with its claim state and a Claim button.
- **Suggestions** (`/suggestions`) ranks what's worth claiming next — titles that are release-ready — and each member can hide suggestions they're not interested in.
- **Title pages** (`/title/…`) show everything about one title: details, what's claimed and released per season, the full claim history with its events, and (with the [forum](../modules/forum.md) on) its discussion.

A **Requested** badge marks titles or seasons a tracker user asked for; the [Requests page](../modules/requests.md) lists them all with rewards and who in the group claimed them.

## The claim dialog

The Claim button opens the only place a season is picked. One pass, top to bottom:

1. **Pick the season.** TMDB's seasons are listed (specials last), each showing how many are already claimed or blocked. TMDB doesn't list the season you want? "Another season number…" claims any season number ([decision 0002](../../reference/decisions/0002-season-numbering.md)).
2. **Pick the variants.** One row per variant you want to claim: a column per group **attribute** (resolution, dynamic range, … — values cascade) and per **qualifier** (cut, extra). Members can type a new cut value where the profile allows it ([decision 0006](../../reference/decisions/0006-custom-qualifier-values.md)).
3. **Watch the checks.** Each row is checked live against the group's rules: taken by someone else? blocked title or season? a release already exists (a warning you confirm through)? over the group's active-claim limit?
4. **Add a public label** if it helps (up to 40 characters, one per row): free text every member sees next to the claim, such as `REPACK` or `PROPER2`. It never affects which release completes the claim.
5. **Add private notes** (up to 1000 characters, visible only to you) — one shared field for all rows.
6. **Claim.** One button claims every valid row.

Blocked titles and seasons (staff moderation) simply don't offer a claim. The claim form's rules — what the group claims, how long, limits — are in [Group settings](../managers/settings.md).

## After claiming

Your claims live on **My claims** ([the next page](my-claims.md)): renew, edit, release or delete them. Expiry reminders arrive in your **Inbox**. When a matching release appears on a tracked tracker, the claim completes on its own — you'll see it in your [history](my-claims.md#history) and, with contribution on, in your standing.