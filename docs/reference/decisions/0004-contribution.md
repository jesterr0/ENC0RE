# 0004: Contribution module

Status: **accepted** (owner approved the direction 2026-12-03: a core module, off by default; values, rules and the fall-off period are settings; one minimum for everyone). Built 2026-12-03. Scope: the [Contribution module](../../using/modules/contribution.md) page.

## Decision

1. **A core module, off by default** (`contribution.enabled`). Off: the Contribution page and its navigation link are hidden, every endpoint except the managers' settings answers `404 module_disabled` for every role, `GET /api/v1/me` has `contribution: null`, and no entries are written. Entries already written are kept.
2. **Ledger.** Table `contribution_entry` (migration `0006`): one entry per completed claim (`claim_id` unique) plus manual adjustments. The completion's transaction writes it (`enc0re.contribution.award`, called by `complete_claim`), so automatic and manual completions both earn, and a replayed or racing completion can't award twice (`INSERT … ON CONFLICT DO NOTHING`).
3. **Value.** Rules (`contribution.rules`), first match wins: a rule matches variant key pairs (`{"res": "2160p"}`, qualifiers too: `{"cut": "directors"}`) and gives points per movie and/or per episode of a season. A rule without a value for the scope is skipped. The last rule is the default: it matches everything and values both. A season's episode count comes from the catalog at completion; a season the catalog doesn't list, or lists without a count, gets an entry with no points ("needs value") that a manager sets with a reason. Optional rounding of a season up to a whole point.
4. **Active, all-time, status.** Active points are summed at read time over `earned_at > now − window` (default 42 days), so changing the window applies to everyone at once; an entry falls off at `earned_at + window`. All-time points never fall off. Status against one site-wide minimum (default none, so everyone is on track): **on track** (active ≥ minimum and still ≥ minimum after what falls off within the warning days, default 14), **at risk** (on track now, below after that), **below** (active < minimum), **new** (would be at risk or below but joined within the grace days, default 42). Adjustments count and fall off like other entries. Deactivated members are left out.
5. **Notices.** The worker stores each member's status (`contribution_standing`) every iteration; a change resets the member's notice. A member whose stored status is at risk or below sees one banner under the header until they dismiss it; the next change shows it again. No email.
6. **Rule changes** apply to new entries only. A manager revalues a member's entries on purpose ("Revalue under current rules"); an entry the rules still can't value keeps the points a manager set.
7. **Enabling late.** Turning the module on offers a backfill: entries for every completed claim without one, under the current rules, earned at the claim's completion time. Idempotent.
8. **Views.** Members: their own totals, status, active entries with the date each falls off (older ones on request), and what their active claims would earn ("pending", not counted). Managers: every member with active and all-time points, status and last completion, sorted below → at risk → new → on track, filterable by status; per member, adjustments (±, with a reason, recorded with the manager, optionally dated in the past), setting an entry's points, and revaluing.
9. **API.** Read API: `GET /api/v1/me` adds `contribution` (active, all-time, status).

## Added later

- Per-label minimums and "exempt" (2026-12-03, [member labels](../../using/managers/members.md)): a member's minimum is the lowest among their member labels, else the site-wide one; an exempt label means always on track.
- Episode counts in `claim.completed` (2026-12-03): `completion.episode_count` in the consumer contract, the same catalog count the contribution entry uses.

## Not done

- A `contribution.status_changed` event for outbound hooks: the outbox is per claim today (`enc0re.outbox.publish(db, claim, …)`), so a member-level event needs an outbox change first.
- Leaderboards, rewards, automatic demotion, points for anything but completed claims, email (out of scope).
