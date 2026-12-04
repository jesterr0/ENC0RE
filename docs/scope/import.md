# Scope: member and points import

Status: **dropped** 2026-12-03 (owner). Nothing gets built. Members join through invite links, and managers add carried-over points as contribution adjustments by hand and assign labels by hand. Groups are small, so this is enough. Adjustments are dated the day they are made, so a carried-over lump counts as active points for one window (42 days by default) and as all-time points after that. The owner accepted this: points are informational only for now. If that ever matters, the smallest fix is an optional past "earned on" date on adjustments (about 2–3 hours). `PROJECT_PLAN.md` stays as it is. The draft below is kept for reference.

## Problem

The proposed import covers members and contribution points. Enc0re has no bulk import, and `PROJECT_PLAN.md` rules out data imports entirely.

## Proposal

**Command.** `enc0re import FILE.json` reads one documented JSON file and, by default, only reports what it would do. `--apply` writes it, in one transaction. `--links FILE.csv` (required with `--apply`) is where the new members' password links go.

**Format** (version 1):

```json
{
  "format": "enc0re-import",
  "version": 1,
  "members": [
    {
      "username": "alice",
      "role": "member",
      "active": true,
      "joined_at": "2024-03-01T00:00:00Z",
      "labels": ["Encoder"],
      "points": [
        { "points": 120, "earned_at": "2025-06-01T00:00:00Z", "note": "Before the move" },
        { "points": 3, "earned_at": "2026-11-20T00:00:00Z" }
      ]
    }
  ]
}
```

- `username` follows the same rules as an invite signup. `role` is `member` or `manager`. `active` defaults to true. `joined_at` is kept as the account's creation date, so the contribution grace period ("new") applies only to people who really are new.
- `points` are dated entries, 0.01–99999.99 each. Active points count entries inside the window, as today, and all-time points count every entry. An exporter can send one entry per old completion, or collapse everything older than the window into one entry per member. Both give the same totals.
- `labels` are matched by name (case ignored). A name with no label is created with the default colour (decision 3).

**What it writes.**
- **Members:** created with no usable password. They can't log in until they set one through their link.
- **Password links:** one reset link per new member, written to the CSV (`username,link,expires_at`), valid 14 days. The usual 72-hour limit stays for links issued in the browser. A member who misses the window gets a new link from the Members page, as today.
- **Points:** `contribution_entry` rows of a new kind `imported` (no claim, no rule, the note as reason). They count and fall off like adjustments. Revaluing leaves them alone. Managers can still set their points or add adjustments.
- **Nothing else:** no claims, no events, nothing in the outbox.

**Where it may run** (decision 4). Only on a fresh install: no claims and no members other than managers. A manager account whose username matches an imported member is that member: the import adds points and labels to it and leaves its password and role alone. Anything else makes the command stop before writing. To redo an import, reset the database and run it again.

**Report.** Without `--apply`, and before writing with it: members to create, managers matched, labels to create, points per member (active and all-time), and every problem with its JSON path (`members[4].points[2].earned_at: not a date`). Any problem stops `--apply`. The exporter fixes its data and runs again.

**Docs.** `docs/import.md` describes the format, the command and the exporter's job. `PROJECT_PLAN.md:30` becomes: "Group-specific exporters and site migrations stay out. A generic, documented import format (`enc0re import`, members and points) is in. Each group writes its exporter in its own repository."

## Decisions

1. **Passwords:** not imported. Members set a new one through a link. (Owner, 2026-12-03.)
2. **Points:** dated entries (recommended). The alternative is two numbers per member, active and all-time, but an active total with no dates can't fall off at the right time.
3. **Labels:** included by name, and created when missing (recommended). Alternative: leave labels out, and managers assign them after the import.
4. **Target:** a fresh install only, all or nothing, with a report first (recommended). Merging into a live site would add 1–2 days for clashing usernames and partial runs.

## Out of scope

- Claims, claim history, releases, sightings.
- Old password hashes.
- Forum and News posts, tools, avatars, themes, personal CSS.
- Importing into a site that already has members or claims.
- An upload page in the browser. It's a one-time job for whoever runs the server.

## Tests

- Without `--apply`, nothing is written and the report lists members, matched managers, labels and point totals.
- `--apply` creates members with `joined_at`, role, active flag and labels, and writes the links CSV. Each link sets a password once and then logs in.
- An imported member can't log in before using the link.
- Imported entries count toward active and all-time, fall off at `earned_at + window`, and survive revaluing.
- A manager with a matching username gets points and labels but keeps their password and role.
- The command refuses when claims exist, when non-manager members exist, or when the format or version is unknown. A bad row reports its JSON path, and nothing is written.
- A missing label is created. An existing label matches whatever its case.

## Estimate

About 1 day: half a day for the command, validation and the new entry kind, and a few hours for tests and `docs/import.md`.
