# Scope: manager activity log

Status: **built** 2026-12-04 (owner took all five recommendations). Differences from this note: the target filter is set by clicking an entry's target (or **Activity** on a member's row), not a free picker; a title target's type is its media type (`movie`, `tv`) so the page can link to it; the coverage test checks that every manager write route's code calls `activity.` (two preview routes are exempt), not a list of actions per route; a moderator's own topics and posts are not logged, except restores (moderators only).

## Problem

Several people can manage a group: managers, and members with a forum-moderator label. When a setting changes, a member is deactivated, points are adjusted or a forum post disappears, nobody can see who did it or when. Claims already keep their own history (`claim_event`), and a few tables keep the last editor (`instance_setting.updated_by_id`), but nothing keeps a record over time. Managers need one list of staff actions, with who, what, when and what changed.

The log is a record for managers. It is not an undo, not a notification and not an event for extensions.

## Proposal

**What gets an entry.** Every write a manager makes through a manager-only route, plus forum moderation by any moderator. Members' own actions on their own things (claiming, cancelling their own claim, posting, ticking a tool, their avatar and tokens) get no entry. The worker's automatic work (expiry, automatic completion, catalog refresh) gets none either.

| Area | Actions |
| --- | --- |
| Settings | group settings, variant profile applied, branding (text and images), theming (settings, themes, assets), contribution / tools / forum settings, catalog refresh requested |
| Members | invite created / revoked, password reset link issued, role changed, deactivated / reactivated, avatar removed, labels assigned, a member's API token revoked |
| Labels | created, edited, deleted, reordered |
| Claims | extended, cancelled (someone else's), completed by hand |
| Releases | sighting dismissed / confirmed / re-matched, delivery retried |
| Sources | created, edited (mode, enabled), token rotated |
| Blocked titles | blocked or reason edited, unblocked |
| Contribution | adjustment added, entry value set, member recomputed |
| Tools | tool created / edited / deleted / reordered, release published / edited / deleted |
| Forum | categories created / edited / deleted / reordered; moderators: topic pinned, locked, moved, deleted; someone else's post edited, removed, restored |

**An entry** has: time, actor (and the actor's username at that moment, so a renamed or deleted account still reads right), an action key such as `member.role_changed`, the target (type, id, and a label such as the username, title name or category name, also kept as text), and details. For edits, details hold `changes: {field: [before, after]}`. Long text (custom CSS, Markdown bodies, a variant profile) is recorded as "changed" without the text (decision 4). Secrets are never recorded: a rotated source token or a reset link shows only that it happened.

**Writing it.** One helper, `activity.record(db, actor, action, target, **details)`, adds the row in the caller's transaction, so an action that rolls back leaves no entry. It is called from the service functions where they exist (`blocks.set_block`, `contribution.adjust`, `forum.update_topic`, …) and from the route otherwise. `event_types.py`-style, the action keys live in one list (`activity.ACTIONS`) with a human sentence for each, and a test checks that every manager-only write route has at least one action.

**Seeing it (managers only, decision 1).** A new page `/activity`, linked from the manager part of the nav next to Members:
- newest first, paged (50 a page);
- filters: area (the table's rows), actor, target (e.g. one member, so "what happened to this account"), date range;
- each row: time, actor (`MemberName`), a sentence ("qa changed alice's role from member to manager"), and the changes when expanded;
- links to the target where there is a page (member, title, claim, forum topic, tool).

The member's row on Members gets an "Activity" link that opens `/activity?target=member:ID`.

**Retention (decision 3).** Kept forever. The volume is small (staff actions, not member traffic).

**Storage.** Migration `0013` (not `0012`: see `migrate.SQUASHED`): `activity_entry` (id, at, actor_id → `app_user` ON DELETE SET NULL, actor_name, action, target_type, target_id NULL, target_label, details JSONB). Indexes on `at`, `(target_type, target_id, at)` and `(actor_id, at)`. Append-only: no route updates or deletes a row.

**API (browser).** `GET /api/activity` (managers): `?area=&actor=&target=type:id&from=&to=&page=`; returns entries with the sentence pieces, and the list of areas and actors for the filters.

## Decisions (owner)

1. **Who sees the log:** managers only. *(Recommended.)* Alternative: moderators also see the forum rows. Recommend managers only: moderators already see the forum itself, and one rule is simpler.
2. **Claim actions:** managers' extend, cancel and manual completion also go into the activity log, linking to the claim, even though the claim's history has them. *(Recommended.)* Otherwise "what did this manager do today" misses them.
3. **Retention:** kept forever. *(Recommended.)* Alternative: a setting that prunes after N days. Add it later if the table ever grows.
4. **Long text:** "changed" only, no before/after for custom CSS, Markdown and variant profiles. *(Recommended.)* Keeping full copies would make the log a second store of every theme and post. Short values (names, numbers, flags, modes, roles) keep before and after.
5. **Back-fill:** none. The log starts empty at upgrade. *(Recommended.)* The `updated_by_id` columns only know the last editor, not a history.

## Out of scope

- Undo or revert from the log.
- Members' own actions, logins and failed logins (a security log is a separate gap).
- Worker actions (expiry, automatic completion, catalog refresh).
- Events for extensions (`activity.*`) and read API access.
- Export (CSV) and pruning.
- Notifications about entries (G13).

## Tests

- **Recording:** one test per area that the action writes the expected entry (action key, actor, target, changes); a rolled-back action (e.g. a refused block) writes nothing; a secret (source token, reset link) never appears in `details`.
- **Coverage:** every `Manager` write route and every moderator-only forum action has an action key (a test walks the app's routes).
- **Members' own actions:** claiming, cancelling one's own claim, posting, editing one's own post write nothing.
- **Permissions:** members and moderators without the manager role get 403 on `GET /api/activity`; anonymous gets 401.
- **Filters:** area, actor, target, date range and paging; a deleted actor still shows its username.
- **Append-only:** no route changes or deletes an entry.

## Estimate

1–2 days: half a day for the table, helper and the ~60 call sites; half a day for tests; half a day for `/activity` and the Members link; a browser pass.
