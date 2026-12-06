# Scope: contribution module

Status: **built** 2026-12-03, as `docs/decisions/0004-contribution.md`. What differed: the scope's "points per movie, or per episode" became one rule with both values (`movie`, `episode`), either left empty to pass that scope to the next rule; adjustments fall off like other entries; there is no `contribution.status_changed` event yet (the outbox is per claim); notices are a banner under the header, dismissed by the member. Approved direction (owner, 2026-12-03): a core module, off by default; point values, what they're worth and the fall-off period are settings; one minimum for everyone, with room to customise.

## Purpose

Show whether each member releases work regularly, and who doesn't. A member earns points when one of their claims completes. Points count toward the member's standing for a set period, then fall off, so a burst of work followed by nothing shows up as falling behind. A second tally keeps every point ever earned.

Work means completed claims. Nothing else earns points in this version.

## Behaviour

| Area | Rule |
| --- | --- |
| Module | Off by default. Managers enable it under Settings. Disabled: navigation and endpoints hidden and blocked, data kept (as for every optional module). |
| Earning | When a claim completes (automatic or manual), the member gets a ledger entry: claim, points, earned time (= completion time). Written in the completion transaction, so a completion and its points commit together and a replay can't award twice (one entry per claim, unique). |
| Value | Managers define rules: a match on scope (movie, season) and variant attributes (e.g. `res=2160p`), and a value: points per movie, or points per episode for a season. First matching rule wins; a default rule catches the rest. Option: round a season's total up to a whole point. |
| Episode count | Taken from the catalog when the claim completes. A season the catalog doesn't list, or lists without a count, gets an entry with no points marked "needs value"; a manager sets it (with a reason) from the contribution page. |
| Active points | Sum of entries earned within the last *window* days (default 42). Computed at read time, so changing the window applies to everyone at once. |
| All-time points | Sum of every entry. Never falls off. |
| Pending | Active claims show the points they would earn under the current rules. Not counted. |
| Minimum | One site-wide minimum of active points (default: none set, so everyone is "on track" until a manager sets one). Later, with member labels: a per-label override or "exempt"; a member with several labels uses the lowest minimum. |
| Grace | Members who joined within the grace period (default 42 days) are shown as "new", not "below". |
| Status | **On track**: active ≥ minimum and still ≥ minimum after the entries that fall off in the next *warning* days (default 14). **At risk**: on track today, below after those fall off. **Below**: active < minimum. |
| Member view | Own active and all-time points, status, each active entry with the date it falls off, pending claims and their value. |
| Manager view | Every member with active, all-time, status, last completion; sorted below → at risk → on track; filter by status. Manual adjustment (positive or negative, with a reason, recorded with the actor). |
| Notices | In-app notice to the member on entering "at risk" and "below" (once per change). No email (PROJECT_PLAN). A later notification-channel extension can subscribe to the same events. |
| Rule changes | Apply to future entries only. Existing entries keep their points; a manager can recompute a member's entries on purpose. |
| Enabling late | On first enable, an optional backfill creates entries from past completions under the current rules. |
| API | When enabled, "who am I" (personal API tokens) includes active points, all-time points and status. |

## Settings (defaults)

`contribution.enabled` false · `contribution.window_days` 42 · `contribution.rules` one default rule worth 1 point per movie, 0.5 per episode · `contribution.round_up_seasons` false · `contribution.minimum` null · `contribution.grace_days` 42 · `contribution.warning_days` 14.

## Out of scope

Leaderboards, rewards, automatic demotion or removal, points for anything other than completed claims, email.

## Depends on

Member labels for per-label minimums only; the module ships without them using the site-wide minimum. Personal API tokens for the API field.

## Tests

Concurrent completions award once per claim; replayed sightings award nothing extra; window change moves points between active and fallen off; status at the boundaries (exactly at minimum, entry falling off on the warning edge); unlisted season gives a "needs value" entry; disabled module blocks every endpoint for every role; backfill is idempotent; upgrade from the previous release with the table empty.

## Estimate

4–6 days: ledger table and migration, rule evaluation, completion hook, member and manager pages, notices, settings UI, backfill, tests.
