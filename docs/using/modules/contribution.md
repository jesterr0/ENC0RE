# Contribution

The contribution module turns completed claims into a standing for the group: points for completed claims, an active window they count in, and a minimum everyone keeps. It is **off by default**; an Admin turns it on under **Settings → Modules**. It has no leaderboard and rewards nothing but completed claims ([decision 0004](../../reference/decisions/0004-contribution.md)).

## For members

**Contribution** (`/contribution`) shows your own points and standing: what counts, the active window, and how you're doing against the group's minimum. Points come from **completed claims** — automatic or manual — inside the window.

When contribution is on and you're at risk or below the minimum, the home page shows a notice banner; your claims page and inbox keep you posted as usual.

## For staff

Managers see **every member's standing** on the same page, and can **adjust points** — for the bonuses, corrections and goodwill adjustments groups actually need. Select a member and use **Add an adjustment**: points (positive or negative, up to ±100,000), a reason you write, and an optional type (Bonus, Correction, Carry-over, Other). An adjustment isn't tied to a claim. An adjustment can be dated in the past (**Earned on**): one older than the window counts toward all-time points only, which is how points from a previous site carry over. To bring many over at once, see `enc0re import-contribution` in the [command line reference](../../reference/cli.md#moving-from-another-site).

## Rules and settings

The module's values are instance settings ([decision 0004](../../reference/decisions/0004-contribution.md) records why each is a setting):

- **Points rules**: what a completed claim is worth.
- **Active window**: how far back points count.
- **Minimum**: the standing every member keeps; per-[member label](../managers/members.md#member-labels) minimums apply (the lowest among a member's labels wins), and an "exempt" label means always on track.

- **Weekly report** (admins): once a week, at a day and hour in UTC, every member's points and standing go to staff through an extension that listens for it, such as a staff chat room ([`ops.points_report`](../../reference/contracts/completion-event.md#event-opspoints_report-version-1)). Nothing is sent without such an extension.

## Integration

`GET /api/v1/me` on the [read API](../../reference/contracts/read-api.md) carries a contribution snapshot, so your own tools can show a member's standing.