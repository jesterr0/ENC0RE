# Scope: tools

Status: **built** 2026-12-03 (approved the same day). The owner took recommendations 1, 3, 4 and 5. For decision 2 they chose a notice inside the Tools area instead of a site-wide banner.

Differences from this note, as built:
- The Markdown preview is `POST /api/tools/preview` (managers, behind the module switch), not `/api/markdown/preview`.
- `![alt](url)` renders as "!" and a link to the image, not as an image.
- Ticking needs acknowledgments on: with them off, the tick routes answer 404 `acknowledgments_disabled`.
- Read API `/tools` gives `up_to_date: null` while acknowledgments are off.
- `GET /api/session` also has `tools_acknowledgments`, and every session response (login, setup, invite, reset) now carries the module flags.

Owner's shape (2026-12-03):
- This is a streamlined **Tools** module. It does the same job as the tool directories groups run today, with less to build.
- **News moves to the forum.** The forum gets its own scope note later, so News is not part of Tools.
- Announcements go out as **events to extensions**, not through a webhook in core.
- **Only managers** write.

## Problem

Groups hand their members tools: encoding scripts, presets and plugins, each with versions. Members need to:
- find the current download and see what changed;
- know when they're behind, and be told plainly when an update matters.

Managers need to:
- publish a new version;
- see how many members have confirmed they run it;
- have it announced in the group's chat.

Today that means a separate site or a pinned chat message.

PROJECT_PLAN's "Optional site modules" table describes Tools this way: "A manager publishes a new version. Members can find its download and changes. Acknowledging an earlier version leaves the new notice visible."

## Proposal

**Module.** Tools is optional and off by default.
- Settings: `tools.enabled` (default off) and `tools.acknowledgments` (default on; see decision 1).
- When the module is off, the nav link is hidden. Every route except settings answers 404 `module_disabled`. The data stays. This copies the contribution module's pattern: `require_enabled`, plus `tools_enabled` on `GET /api/session`.

**Tools (managers).** A tool has:
- a name: unique, 1–100 characters;
- a description: Markdown, at most 10,000 characters;
- an optional download link: `http` or `https`, at most 500 characters;
- a position.

Managers can add, edit, delete and reorder tools. Reordering uses Up/Down buttons, as with member labels. Deleting a tool deletes its releases and acknowledgments, after a confirmation.

**Releases (managers).** A release belongs to one tool and has:
- a version: free text, 1–50 characters, unique per tool;
- a changelog: Markdown, 1–20,000 characters;
- an "important" flag;
- an "announce" flag (see decision 3);
- the author, the time, and who edited it last and when.

The newest release is the latest one created. Version strings are never compared. Managers can edit a release (version, changelog, important) or delete it. If the newest release is deleted, the one before it becomes the newest.

**Acknowledgments (members).** A member ticks "I'm up to date" on a tool. That records the tool's newest release at the moment of the tick.
- A member is up to date when their recorded release is the tool's newest release. A new release therefore unchecks everyone at once, and no rows are touched.
- Unticking deletes the record.
- "Mark all up to date" sends the release IDs the page showed.
- Both actions answer 409 `tool_updated` when a newer release has appeared since the page loaded. A member never confirms a release they haven't seen.

**Members' view (`/tools`).**
- Tools in manager order, each with:
  - name, description and download button;
  - newest version, date and changelog;
  - older releases folded under "History";
  - the "I'm up to date" tick.
- A search box filters on name, description, version and changelog.
- The nav link shows how many tools the member hasn't confirmed.
- While any unconfirmed newest release is marked important, the nav badge is highlighted (decision 2). `/tools` opens with a callout that lists those tools, each with its "I'm up to date" button. There is no site-wide banner.

**Managers' view.** The same page, plus:
- add and edit controls;
- per tool, "N of M members up to date". M counts active members.

**Markdown.** The server renders it with `markdown-it-py` (CommonMark, raw HTML off) and cleans the output with `nh3`. Rendering happens on read, because the lists are short.
- Links get `rel="noopener noreferrer nofollow"`.
- Images are not allowed in the first version (decision 5).
- A manager-only `POST /api/markdown/preview` drives the editor's preview.
- Both libraries are MIT-licensed. Add them to `THIRD_PARTY_NOTICES.md`.

**Events (consumer contract 1.2).**
- A new release publishes `tool.released` through the outbox, in the same transaction as the release.
- Consumers opt in by naming the type in `events`, as the claim lifecycle event types work.
- A chat announcer (Matrix, Discord or other) can be implemented as an extension.
- Payload, version 1:

```json
{
  "event_id": "…",
  "type": "tool.released",
  "version": 1,
  "occurred_at": "…",
  "tool": {"id": 3, "name": "…", "download_url": "…", "path": "/tools#tool-3"},
  "release": {"id": 12, "version": "2.4.0", "important": true, "announce": true,
              "changelog": "<Markdown source>", "author": "…", "created_at": "…"}
}
```

  - `path` is relative, because the core has no public URL setting. The extension adds its own base.
  - Edits and deletions publish nothing.
- Contract changes:
  - Events without a claim are new in 1.2. The contract's sentence "every event carries the same `claim` object" becomes "every claim event…".
  - `outbox.publish()` gains a claim-less form. `outbox_event.claim_id` is already nullable, and delivery orders events by creation time.
  - The test kit's rules and `sample_event` follow, and `test_testkit.py` checks that they agree.

**Read API 1.6 (decision 4).**
- New endpoint: `GET /api/v1/tools` returns `[{id, name, download_url, latest: {version, important, created_at}, up_to_date}]`. `up_to_date` is for the token's member.
- An external tool can use it to check whether the member runs the newest version.
- It answers 404 `module_disabled` while the module is off.

**Storage.** Migration `0009`:
- `tool`: id, name unique, description, download_url, position, created_at, updated_at.
- `tool_release`:
  - columns: id, tool_id → `tool` ON DELETE CASCADE, version, changelog, important, announce, author_id → `app_user` ON DELETE SET NULL, created_at, edited_at, edited_by → `app_user` ON DELETE SET NULL;
  - unique on (tool_id, version);
  - index on (tool_id, id).
- `tool_ack`:
  - columns: id, member_id → `app_user` ON DELETE CASCADE, tool_id → `tool` ON DELETE CASCADE, release_id → `tool_release` ON DELETE CASCADE, acked_at;
  - unique on (member_id, tool_id).

**API (browser), under `/api/tools`.**
- Settings, managers only. Like contribution, these work while the module is off:
  - `GET /settings` and `PATCH /settings`.
- Members:
  - `GET /` (with `q`) returns the tools with their releases and `up_to_date`, plus `outdated` and `important_outdated` counts. Managers also get `up_to_date_count` and `member_count`.
  - `PUT /{id}/ack` with body `{release_id, acked}`.
  - `POST /ack-all` with body `{releases: {tool_id: release_id}}`.
  - Both answer with the new counts.
- Managers:
  - `POST /`, `PATCH /{id}`, `DELETE /{id}`, `PUT /order`;
  - `POST /{id}/releases`, `PATCH /releases/{id}`, `DELETE /releases/{id}`.
- `GET /api/session` gains `tools_enabled` and the member's two outdated counts, so the nav badge needs no extra request.

## Decisions (owner, 2026-12-03)

1. **Acknowledgments setting.** PROJECT_PLAN says acknowledgment tracking is "for groups that enable it."
   - *Recommended:* a `tools.acknowledgments` setting, on by default. When it's off, the ticks, badge and callout are hidden.
   - Alternative: always on with the module.
2. **Important releases:** a notice inside the Tools area only: a highlighted nav badge and a callout at the top of `/tools`. It goes away once the member confirms. No site-wide banner.
3. **Announcing.**
   - *Recommended:* an "Announce" checkbox per release, on by default, carried in the event as `announce`. The extension skips releases with `announce: false`, so a manager can publish a typo fix quietly.
   - Alternative: every release is announced.
4. **Read API `/tools`.**
   - *Recommended:* yes, as read API 1.6.
   - Alternative: leave it out until a tool needs it.
5. **Images in Markdown.**
   - *Recommended:* none in the first version. Screenshots can be links.
   - Alternative: allow images, but only from this site's `/media/` (uploads reuse the theme asset upload). That adds about half a day.

## Out of scope

- News. It moves to the forum's scope note.
- The forum.
- Hosting the downloads. A tool links to wherever its files live.
- A list of which members are behind (counts only).
- Per-tool visibility (by label or role).
- Version comparison or semantic versions.
- Outbound delivery from core: webhooks, Matrix, Discord.
- Events for edits or deletions.

## Tests

- **Module:** off answers 404 `module_disabled` on every route except settings, and keeps the data; the session flags follow the setting.
- **Permissions:** members get 403 on every manager route; anonymous gets 401.
- **Validation:**
  - name unique and 1–100 characters;
  - download link must be `http` or `https`;
  - version unique per tool;
  - changelog required;
  - length limits.
- **Acknowledgments:**
  - ticking records the newest release;
  - a new release makes the member outdated;
  - a stale `release_id` answers 409 `tool_updated` on both tick and mark-all;
  - deleting the newest release falls back to the one before, and acknowledgments of the deleted release are gone;
  - the outdated and important counts are right.
- **Markdown:** raw HTML and `javascript:` links are stripped; links get `rel`.
- **Events:**
  - a release writes exactly one `tool.released` with the documented keys;
  - only consumers that name the type get it;
  - edits publish nothing;
  - the test kit agrees.
- **Read API:** `/tools` returns the exact keys, `up_to_date` is for the token's member, and the route answers 404 while the module is off.

## Estimate

About 4 days:
- backend and tests: 1.5 days;
- events, contract and test kit: half a day;
- frontend: 1.5 days (page, editor with preview, callout, nav badge, settings);
- browser pass: half a day.
