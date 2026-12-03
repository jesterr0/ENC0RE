# 0002: Season numbering that differs from TMDB

Status: **proposed** (2026-12-02), waiting for the owner's choice. Not in PROJECT_PLAN's scope yet; it is listed under Open questions there.

## The case

Frieren: Beyond Journey's End (TMDB tv 209867). Checked against the TMDB API on 2026-12-02:

- TMDB's default order: **one season of 38 episodes** (plus 26 specials). TMDB-Service uses this order after re-import.
- Release groups and trackers call episodes 29–38 **Season 2** (`Frieren.S02.1080p…`).
- TMDB has the split anyway, as **episode groups** (alternate orderings) on the series: "Seasons" (type 6, production) and "Absolute Order" (type 2) both define *Season 2 = S1E29–S1E38*. Other groups on the same show: "Cours" (3 parts), "Story Arcs" (7).

Earlier TMDB itself had a Season 2 (TMDB-Service's copy from about January 2026 still showed S1 with 28 episodes and S2 with 1), then merged it into Season 1. So TMDB numbering can change after claims exist.

## What happens in Enc0re today

- Claimable seasons are TMDB's default seasons (`catalog_season`). After the merge, nobody can claim "Season 2"; a claim on Season 1 means all 38 episodes.
- A claim made on S2 before the merge stays active, and an `S02` pack still completes it, because matching uses the season number in the release name.
- An `S02` pack with no claim is recorded as a release for S2, a season no page shows. It is silently invisible.
- TMDB-Service itself is correct when it runs: re-importing a series replaces its seasons, removed ones included. On the VM its schedules (`CRON_CHANGES_SYNC`, `CRON_PRUNE`, `CRON_MISSING_ONLY`, `CRON_FULL_SWEEP`) are all `disable`, so its data had stopped at about January 2026. TMDB-Service stores seasons with episode counts, but no episodes and no episode groups.

## How UNIT3D does it

UNIT3D (master, read 2026-12-02) stores **no seasons at all**. It fetches `/tv/{id}` only (no season or episode-group endpoints), keeps `number_of_seasons` and `number_of_episodes` on one `tmdb_tv` row, and refreshes a show when a torrent of it is uploaded or edited (at most every 8 hours; a manual `fetch:meta` command refreshes all). A torrent's `season_number` and `episode_number` are whatever the uploader types (integers ≥ 0, never checked against TMDB). Specials, anime and split seasons get no special handling.

That works for a tracker because a torrent already exists when it is numbered. Enc0re can't copy it whole: a claim names its unit **before** any release exists, so Enc0re needs a list of claimable seasons up front. What Enc0re can take from UNIT3D: trust the release's own season number when matching, and fetch per-show data on demand.

## What any fix needs (the core mechanism)

Whatever the data source, the clean model is the same:

1. **Season layout per series.** The claimable seasons of a series are a list of units, each a TMDB episode range (`Season 2 = S1E29–S1E38`). The default layout is TMDB's own seasons, so nothing changes for ordinary shows.
2. **Claims and releases keep their range.** Store the TMDB episode range with each claim and release next to its unit number. If TMDB renumbers later, the work is still identified, and a check can flag units whose range no longer fits TMDB's data, instead of orphaning them.
3. **Matching through the layout.** A release's season number (`S02`) is looked up in the series' layout. An `S02` that the layout doesn't have goes to review with a reason (`unknown_season`), never to an invisible release.
4. **Changing a layout re-keys like the variant profile does** (milestone 2.2): active claims whose unit changes go to a review list; history keeps what was claimed.
5. **Who sets it:** managers, per installation (installations can number the same show differently). Members can see the layout on the title page.

## Options for where layouts come from

| | Option | Work | Trade-offs |
| --- | --- | --- | --- |
| **A** | **Extend TMDB-Service with episode groups**; Enc0re projects them and offers them as layout presets; managers pick one per series or enter ranges by hand. | TMDB-Service: about a day (`episode_groups` via `append_to_response`, then one call per group, only for series that have groups; tables for groups and their parts). Enc0re: projection about half a day, plus the core mechanism. | Keeps "TMDB-Service owns catalog metadata" (PROJECT_PLAN, data ownership) and one import serves both groups. Needs TMDB-Service's schedules on. Changes the owner's other project. |
| **B** | **Enc0re fetches TMDB itself, on demand** (UNIT3D style): when a manager opens a series' layout, Enc0re calls `/tv/{id}?append_to_response=episode_groups` and the group details, caches them. | About 1.5 days plus the core mechanism. | Fresh data exactly for the shows that matter. Every installation needs its own TMDB API key, and catalog data then comes from two places. Changes the data-ownership rule in PROJECT_PLAN. |
| **C** | **Manual layouts only**: managers type the ranges; no new data. | The core mechanism only. | Works with today's data and no TMDB-Service change. More manual work per show, and typing errors are possible (the editor can check ranges against episode counts). A or B can add presets later without changing the model. |
| **D** | **Follow TMDB strictly**, plus the two safety fixes (unknown season → review; flag claims whose season vanished). | About half a day. | No new concept. Groups that release Frieren as S02 complete those claims by hand. |

The core mechanism (A, B, C) is about 3–4 days: data model and migration, Browse / `check_work` / title page reading seasons through one function, matching, the manager's layout editor with a preview, re-keying review, tests.

## Recommendation

**C now, A later.** Build the layout mechanism with manual ranges first: it fixes the problem for every source of numbering (TMDB groups, TVDB, a tracker's habit), needs no change outside this repository, and its model doesn't change when presets arrive. Then add episode groups to TMDB-Service (A) so the editor can offer "TMDB: Seasons (production)" as a one-click preset. Do the two safety fixes from D in the same step.

Not blocking 0.1.0: adding layouts later is an ordinary migration (every existing claim gets the default layout's range filled in from the catalog).

## Questions for the owner

1. A, B, C or D (or C now and A later, as recommended)?
2. Should members be able to *suggest* a layout for a series (a manager approves), or is it managers only?
3. Should a manager's layout apply only to the TMDB default seasons it replaces, or may a layout also split a season into cours (three parts for Frieren)? The model allows both; the editor and matching are simpler with seasons only.
