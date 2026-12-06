# Scope: stats page

Status: **built** 2026-12-04 (owner took all five recommendations). Differences from this note: the per-member table lists every active member, zeros included, plus deactivated members with completions in the range; `points` and `points_all_time` are null (not absent) for everyone else, and the response has a top-level `points` flag; the per-month table sits under a **Table** disclosure below the chart; no index or migration was needed.

## Problem

A group has no view of its own output. Members and managers can page through `/history` and `/releases`, but nobody can answer "how many releases did we put out this month", "is the group busier than last year" or "who completed the most this quarter" without counting by hand. The core already stores everything needed: completed claims (who, what, when, movie or season), the group's releases (`release`, tied to the group by its release tags), the catalog's episode counts, and, when the module is on, contribution points.

## Proposal

**A page `/stats`**, in the main nav for every signed-in member. One range picker at the top: a year (default: the last 12 months, also each calendar year that has data, and "All time"). Everything on the page follows the range.

**1. Group totals** (a row of figures for the range):
- releases (the group's `release` rows, decision 2);
- completions: movies, seasons and episodes (decision 3);
- members who completed at least one claim;
- right now, not ranged: active claims and active members.

**2. Per month** (a bar chart and the same numbers as a table under it, for screen readers and copying): releases and completions for each month in the range. Plain SVG bars, no chart library. Months with nothing show as zero, not as gaps.

**3. Per member** (a table): member (`MemberName`, labels shown as everywhere else), completions (movies, seasons, episodes), last completion. Sorted by completions, then episodes; any column can be sorted. Deactivated members appear if they completed something in the range, marked inactive. With the contribution module on, managers also see points earned in the range and all-time (decision 1).

**What counts.**
- **A completion** is a claim with `state = 'completed'`, at `closed_at`, automatic or manual alike. Expired and cancelled claims are not counted.
- **A release** is a `release` row, at `coalesce(published_at, first_seen_at)`. These are the group's own releases (matched by group tag): sightings from trusted and observe sources, and review-mode sightings once a manager confirms them (the same releases the existing-release rule sees). A release with no claim counts in the group totals and per month, not under any member.
- **Episodes** for a completed season come from the contribution entry when one exists (the count taken at completion), otherwise from the catalog's current count. A season the catalog doesn't know counts as a season with no episodes.

**Month boundaries:** calendar months in UTC (decision 4).

**Computed at read time** (decision 5): a few grouped queries over `claim` and `release`, no new table and no migration. Index `claim (state, closed_at)` if the query plan needs it (a migration `0015` only in that case).

**API (browser).** `GET /api/stats?from=YYYY-MM&to=YYYY-MM` (signed-in members): `{range, totals, months: [{month, releases, movies, seasons, episodes}], members: [{id, username, labels, active, movies, seasons, episodes, last_completed_at, points?}], years}`. `points` is present only for managers with the module on.

## Decisions (owner)

1. **Who sees what:** every member sees the whole page, including per-member completion counts; contribution points per member are managers only (members already see only their own points). *(Recommended.)* Claims and their owners are already visible to members, so the counts reveal nothing new, and a visible tally is the point of the page. Alternative: the per-member table for managers only.
2. **What "releases" means:** the group's `release` rows only. *(Recommended.)* Other groups' releases are not stored as releases at all (a sighting without the group's tag stays a sighting), so there is nothing else to count.
3. **Completions unit:** show movies, seasons and episodes side by side, sort by completions (movies + seasons). *(Recommended.)* Alternative: a single "items" number, or episodes as the main measure; a season of 22 episodes and a movie are not the same amount of work, which is why both stay visible.
4. **Month boundaries:** UTC. *(Recommended.)* The core has no group time zone setting; adding one only for this would move a few completions near midnight on the last day of a month. Alternative: a `group.timezone` setting used here (and later by notifications).
5. **Storage:** none; compute on each request. *(Recommended.)* The tables are small (a group completes hundreds of claims a year, not millions). A monthly rollup table can come later if the page gets slow.

## Out of scope

- Breakdowns by variant (resolution, cut), media genre or source. A later addition to the same page.
- Claim funnel figures (claimed, expired, cancelled per month).
- Stats in the read API (`/api/v1`) and events; a read API version bump can add them later.
- CSV export, charts other than the monthly bars, comparisons between ranges.
- Stats on the forum and tools.
- Public (signed-out) stats.

## Tests

- **Counting:** completed claims count once in their `closed_at` month, manual and automatic alike; expired, cancelled and active claims don't count; a release counts in its `published_at` month, or `first_seen_at` when there is none; a release with no claim counts in totals, not under a member.
- **Episodes:** from the contribution entry when present, else the catalog, else zero.
- **Range:** months with no data come back as zeros; `from` after `to` and malformed months are 422; a range boundary is the first instant of the month in UTC.
- **Members:** a deactivated member with completions in range appears marked inactive; one without does not.
- **Permissions:** anonymous gets 401; a member gets the page without `points`; a manager gets `points` only with the contribution module on.
- **Frontend:** the per-month table carries the same numbers as the chart.

## Estimate

1–2 days: half a day for the queries, endpoint and tests; half a day for `/stats` (totals, SVG bars with the table, member table); a browser pass on `enc0re_dev`. A time zone setting (decision 4, alternative) adds about two hours.
