# 0002: Season numbering that differs from TMDB

Status: **accepted** (owner, 2026-12-02), with the simplification below: no per-series configuration.

> **Owner's simplification:** Enc0re is not a media database to curate. A member picks the show and a season number and claims the pack; a release named `… S01 …` with the claimed attributes completes it. Nobody edits a show's numbering. So point 4 is reduced to: TMDB-Service stores episode groups, and Enc0re shows them on the title page for members to pick a season number from (Frieren: "Seasons" → Season 2, S1E29–S1E38). No manager setting, and no rule deciding which groups are "season-style" (owner, 2026-12-02: show them all, the member picks).

**Principle (owner, 2026-12-02):** treat TMDB as a metadata provider, not as the authority over Enc0re's structure. Releases decide season numbers; TMDB supplies IDs, names, dates, posters and suggestions. Edge cases are then handled the way UNIT3D does, by accepting what releases say.

## Decision

**A season number in Enc0re is the release's numbering**, the number in release names and in a tracker's season field (UNIT3D's `season_number`). TMDB supplies metadata only: which seasons to suggest, their names, episode counts and air dates.

1. **Claims stay as they are:** `(media_type, tmdb_id, season_number, variant_key)`. No episode ranges in claims or releases. Matching already compares the release's season number with the claim's, so it doesn't change.
2. **Members can claim a season TMDB doesn't list** (UNIT3D style): the claim dialog accepts a season number, says "TMDB lists seasons 1–N; claim Season M anyway?", and the claim keeps that number. Browse and the title page then show that season (from claims and releases), so it doesn't disappear.
3. **TMDB's default seasons are the suggestions**, as today. They are right for about 97% of series (measurements below).
4. **Episode groups are optional per-series metadata.** TMDB-Service stores them; a manager can pick one group for a series as "how releases number this show" (Frieren: "Seasons", where Season 2 = S1E29–S1E38). Browse and the title page then show that group's parts as the seasons, with their episode counts. Groups are **never applied automatically**: most of them are production or DVD orders that releases don't follow.
5. **Sightings for a season nobody claimed and TMDB doesn't list** are recorded as releases for that season number and show on the title page, not dropped out of view.
6. **The release source contract** (`docs/contracts/release-source.md`) says plainly that `season` is the release's own numbering. No version change: that's what adapters already send.

### Why this is the low-regret core choice

- **No data migration now or later.** Claim identity doesn't change; only where the list of suggested seasons comes from changes.
- **Same unit as the trackers.** A UNIT3D torrent's `season_number` maps 1:1 onto a claim, so adapters stay simple.
- **TMDB renumbering can't break claims.** When TMDB merges or splits seasons (Frieren went from S1 + S2 to one S1 in 2026), only the display metadata changes; claims, releases and history keep their numbers.
- **Episode groups are additive.** They can arrive in TMDB-Service later without touching claims. If episode claims ever come (reserved in PROJECT_PLAN), they use the same numbering: season M, episode E as releases name them. Enc0re never needs TMDB's episode lists or counts for that (owner, 2026-12-02): TMDB-Service supplies the basics (titles, seasons, names, dates, posters, external IDs) and episode counts are display only.

The cost of the alternative (TMDB numbering plus a stored episode range in every claim and release, translated at match time) is a mapping layer that has to be right for every show, edited by people, and re-keyed whenever TMDB changes. It buys exact episode coverage, which nothing in the first release uses.

### The one thing to watch

Overlapping claims: on a show where releases split TMDB's Season 1, one member could claim "Season 1" (meaning TMDB's 38 episodes) and another "Season 2" (episodes 29–38). Handled by showing what each number means: the claim dialog shows the episode count it's based on (TMDB's, or the chosen group's), and once a manager picks the group, Season 1 shows 28 episodes. Not something the core can prevent without episode ranges, and not worth them.

## The case: Frieren (TMDB tv 209867), checked against the TMDB API

- Default order: one season of 38 episodes plus 26 specials.
- Releases call episodes 29–38 Season 2.
- Episode groups on the show: "Seasons" (type 6) and "Absolute Order" (type 2) both define Season 2 = S1E29–S1E38; also "Cours" (3 parts) and "Story Arcs" (7).
- TMDB used to have a separate Season 2 and merged it in 2026. TMDB-Service handles that correctly when it re-imports (tested: `manage_jobs add_series --id 209867` replaced S1 28 + S2 1 with S1 38).

## How often TMDB's default differs (measured 2026-12-02)

TMDB API, 1,000 series from TMDB-Service: the 500 most popular and 500 random ones with at least 5 votes. "Differs" means the series has a season-style episode group (type 6, or a group named like seasons in any language) whose number of non-special parts differs from TMDB's season count.

| Sample | Has any episode group | Season-style group that differs |
| --- | --- | --- |
| Popular, all (500) | 14.4% | 3.0% |
| Popular, Japanese animation (10) | 40% | 20% |
| Popular, not animation (468) | 12.6% | 2.6% |
| Random, all (500) | 8.4% | 2.4% |
| Random, Japanese animation (59) | 16.9% | 8.5% |
| Random, not animation (409) | 5.9% | 1.5% |

So it's not anime only, but anime is several times more likely. The non-anime cases are mostly production or DVD orders that releases don't use: Grey's Anatomy "Production Order" (17 parts vs 22 seasons), Family Guy "Production" (23 vs 24), Lucifer "Production Order" (4 vs 6), Columbo DVD order (13 vs 10). Releases of those shows follow TMDB's default, which is why groups must be chosen by a person per show, not applied by rule. Group types seen, by count: DVD 33, absolute 31, TV 28, digital 28, production 24, original air date 17, story arc 12. Many groups are incomplete (fan-entered).

## How UNIT3D does it (master, read 2026-12-02)

UNIT3D stores no seasons. It fetches `/tv/{id}` only, keeps `number_of_seasons` and `number_of_episodes` on one `tmdb_tv` row, and refreshes a show when one of its torrents is uploaded or edited (at most every 8 hours; `fetch:meta` refreshes all, run by hand). A torrent's `season_number` and `episode_number` are whatever the uploader types (integers ≥ 0, never checked). That's the model in point 2 above. Enc0re can't do *only* that, because a claim names its unit before a release exists, so it also needs suggested seasons (points 3 and 4).

## Work

| Part | Where | Size |
| --- | --- | --- |
| Episode groups: add `episode_groups` to the `/tv/{id}` `append_to_response` (no extra request for the ~90% of series without groups), then one `/tv/episode_group/{id}` request per group; tables for groups and their parts (name, order, episode count, first and last episode, air date); the same in the full sweep's CSV path and the per-series task. Adds roughly a third more requests to a full sweep (groups on ~8–14% of series, often several each). | TMDB-Service | ~1 day |
| Unlisted seasons: `check_work` accepts a season number TMDB doesn't list with an explicit confirmation flag (error code for the dialog), Browse and title page include seasons that have claims or releases, matching records them visibly. Contract wording. | Enc0re core | ~1 day |
| Episode groups in Enc0re: project every group part (`catalog_episode_group_part`); the title page lists the groups under "Other season orders on TMDB", and picking a part fills its position as the season number in "Claim another season". No per-series setting, no season-style rule. **Done 2026-12-02.** | Enc0re | ~half a day, after TMDB-Service |

Not blocking 0.1.0: none of it changes claim identity, so it can land before or after the first release.

## Rejected

- **TMDB numbering plus episode ranges in every claim** (the first draft's option C/A): exact but a mapping layer people must maintain and re-key; nothing in the first release needs episode coverage.
- **Applying episode groups automatically:** wrong for most non-anime shows (production and DVD orders).
- **Enc0re calling TMDB directly** (UNIT3D style fetching): every installation would need a TMDB key, and catalog data would come from two places; TMDB-Service already has the data path and rate limiting.

## Settled details

1. No per-series numbering choice at all (owner: keep it simple). Episode groups only add suggestions.
   - Which groups: all of them, shown as TMDB has them (name, type, parts with episode ranges). Guessing "season-style" groups failed on real data: Frieren has three season splits (one named in Chinese), and type 6 also covers production orders.
   - A season picked from a group is an ordinary claim: if TMDB doesn't list that number, the dialog still asks for the "not on TMDB" confirmation, and names the group and part.
   - Title page only. Browse and Suggestions keep TMDB's seasons plus seasons with claims or releases.
   - Source: TMDB-Service's episode-groups tables (branch `episode-groups`). Without them the projection is empty and the section is hidden. IMDb's datasets were considered as another source and rejected: their license allows individual personal use only, not a database other people use, and their numbering is a third scheme anyway.
2. Unlisted seasons: any number 0–9999 (the contract's range), with the confirmation.
3. Claiming still requires the title in the catalog (`not_in_catalog`). A title new on TMDB waits for the next TMDB-Service sweep and catalog refresh, at most about a day. Claim-by-TMDB-ID for titles not yet in the catalog was offered and declined (owner, 2026-12-02).
