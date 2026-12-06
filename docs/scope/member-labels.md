# Scope: member labels

Status: **built** 2026-12-03 (owner approved all four recommendations the same day: opt-in name colour, fixed Lucide list, managers-only labels included, part 2 now). Differences from this note: labels are ordered with Up/Down buttons rather than by dragging; the contrast warning checks the built-in palette's page backgrounds; migration `0007` already holds part 2's columns (`min_points`, `exempt`); hidden labels' minimums and exempt apply too; a label's minimum applies even when the site sets none; the Contribution page shows a change at once (status is computed when read), the notice on the worker's next pass. Part 2 finishes what decision 0004 (contribution) left for labels.

## Problem

Managers want to mark members the way trackers mark user classes: "Encoder", "Trial", "Retired", "Staff". Today a member is only `member` or `manager`. Labels should show next to usernames, so members can tell who is who. The contribution module also needs them: a trial member may need a higher minimum, a retired member none (decision 0004, "Per-label minimums and exempt").

Labels are not permissions. `role` stays the only thing that grants access.

## Proposal

### Part 1: labels (1–1.5 days)

**Defining labels (managers, Settings → Member labels).** Each label has:

| Field | Rules |
| --- | --- |
| Name | 1–32 characters, unique (ignoring case). |
| Colour | `#rrggbb`. |
| Icon | Optional, picked from a fixed list of about 40 Lucide icons (shield, star, crown, wrench, film, hourglass, …). Stored as the icon's name; no uploads. |
| Colours the name | Optional, at most one per member counts (see Display). |
| Visible to members | On by default. Off: only managers see it (a "watch" or "on leave" note). |
| Position | Drag order; the order labels are shown in, and which one colours a name. |

Limits: 32 labels per site, 8 per member. Deleting a label removes it from its members; the dialog says how many first. Renaming or recolouring keeps every assignment.

**Assigning (managers, Members page).** A "Labels" column with a multi-select per member. Each assignment records who added it and when; managers see that on hover.

**Display.** Labels show wherever a username shows (`MemberName`, used on the title page, claims, history, review, contribution):
- If the member has a label with "colours the name", the username takes the colour of the first such label by position (UNIT3D-style).
- After the name come the icons of labels that have one. Each icon gets the label's name as its tooltip and accessible name.
- Members page, Account and the Contribution page show full chips (icon + name on the label's colour). Chip text is black or white, whichever contrasts more with the colour.
- Settings warns when a colour that colours names is below 4.5:1 against the default theme's dark or light page background, as Branding does.
- Labels with "Visible to members" off show only to managers, everywhere.

**Data path.** Lists in the browser API carry bare usernames. Labels then work like avatars: `GET /api/labels` returns the label definitions plus a username → label IDs map, filtered to what the caller may see. The frontend loads it once per session, next to the avatar map (`lib/avatars.svelte.ts` is the pattern). No list endpoint changes shape.

**Custom CSS hooks.** `.member-name` gains `data-labels="encoder trial"` (label slugs) and each chip gets `.member-label` with `data-label="encoder"`. Both get documented in `docs/theming.md`, so a group can style a label beyond its colour.

**Read API 1.4.** `GET /api/v1/me` adds `labels: [{name, color, icon}]`. Visible labels only, even for managers, because a token is for the member's own tools.

**Storage.** Migration `0007`: `member_label` (id, slug, name, color, icon, colors_name, visible, position, created_at) and `member_label_assignment` (user_id, label_id, assigned_by, assigned_at; primary key user + label; cascades on delete).

### Part 2: per-label contribution minimums (half a day)

Each label gets an optional contribution setting, editable in Settings → Member labels only while the contribution module is on:
- **Minimum override:** a number. A member's minimum is the lowest override among their labels; with none, the site-wide minimum applies (decision 0004, scope "Minimum").
- **Exempt:** a member with any exempt label is always "on track" and never gets the notice. They still earn points, and the Contribution page shows "Exempt".

`summaries()` and `status_of()` in `enc0re/contribution.py` take each member's minimum instead of one site-wide value. A change to a member's labels, or to a label's minimum, takes effect at the next `refresh_standings` (each worker loop). A changed status resets `notice_dismissed`, as now. The members table shows each member's own minimum.

## Decisions (owner, 2026-12-03)

1. **Coloured usernames:** opt-in per label ("colours the name").
2. **Icons:** a fixed Lucide list, no uploads.
3. **Managers-only labels:** included ("Visible to members" off).
4. **Part 2:** now, in the same build.

## Out of scope

- Permissions by label.
- Members choosing their own labels.
- Automatic labels (from points, join date or claim counts).
- `member.*` events for consumers: the outbox is per claim. If a consumer needs label changes, add them with the Tools module's event work.
- Labels in claim event payloads.

## Tests

- **Definitions:** CRUD and limits; name unique ignoring case; colour and icon validation (unknown icon refused); delete removes assignments; reorder.
- **Assignment:** limit of 8; recorded actor and time; managers only (a member gets 403).
- **Visibility:** `GET /api/labels` leaves hidden labels out for members and includes them for managers; read API `/me` lists visible labels only.
- **Contribution (part 2):** lowest override wins; an exempt label beats every minimum; no override uses the site-wide minimum; a label change changes the status at the next refresh and resets the dismissed notice.
- **Docs:** `docs/configuration.md` gets no new settings (labels are rows, not settings); `docs/theming.md` documents the new hooks.

## Estimate

Part 1: 1–1.5 days. Part 2: half a day. Together about 2 days.
