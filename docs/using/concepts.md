# How Enc0re works

Enc0re tracks what your encoding group is working on. Members **claim** a movie or a season they're encoding; when a matching release shows up on a tracker, the claim **completes** automatically. This page explains the pieces; the rest of the guide assumes them.

## Claims

A claim reserves one unit of work — a movie, or one season of a series — for one member, in one **variant**. Claims have four states:

| State | Meaning |
| --- | --- |
| **active** | The member is working on it. It expires unless renewed (the group sets a lifetime). |
| **completed** | A matching release appeared, or a manager completed it by hand. The claim stays as history; the unit is free again. |
| **canceled** | The member released it (with a reason). Others can claim it. |
| **expired** | The lifetime ran out. Others can claim it. |

A claim completes when a release source reports a release, the worker matches it to an active claim, and the release was published after the claim was made (plus the group's tolerance window, default 0). A completion is never undone: if the release is later withdrawn or deleted, the claim stays completed and gets a history entry.

Managers can also **complete a claim by hand** (with a required reason) — for encodes that never appear as a release, or when the matching misbehaves.

## Units: movies and seasons

The catalog comes from your group's [TMDB-Service](https://github.com/jessielw/TMDB-Service) copy. Claims are per season, never per episode: a season pack completes a season claim; a single episode never does. Specials are season 0. Seasons TMDB doesn't list can still be claimed ("Another season number…" in the claim dialog), and releases are recorded for them too. A season's number is the release's own numbering — a show TMDB lists as one season can be claimed and released as S01 and S02 ([decision 0002](../reference/decisions/0002-season-numbering.md)).

## Variants and qualifiers

One title can be encoded many ways. Enc0re splits that into:

- **Attributes** — the dimensions the group defines in its [variant profile](managers/settings.md): resolution, dynamic range, and any others. A claim names one value per attribute (one resolution, one dynamic range…); values cascade (choosing `2160p` offers only the dynamic ranges that make sense with it).
- **Qualifiers** — optional cuts and extras: `cut` (theatrical, extended, directors…), `extra` (IMAX, remastered…). A qualifier a claim doesn't name means "none": a Director's Cut release never completes a plain claim, nor the reverse. Members can type a new cut value when the profile allows it ([decision 0006](../reference/decisions/0006-custom-qualifier-values.md)).

A claim is for exactly one variant (attributes × qualifiers). The claim form checks each row live: is it taken, is the title blocked, does a release already exist, is the group's claim limit reached?

## Sightings, releases and matching

Release sources report what their tracker shows as **sightings**: the tracker's item ID, the release name exactly as shown, when it was published, and any structured evidence (season pack, season number, resolution, group tag). The worker then matches each sighting:

1. **Group:** the release group tag must be one of the group's configured tags — otherwise it's ignored, or sent to review if the group tags aren't set yet.
2. **Media identity:** TMDb ID, else IMDb ID through the catalog.
3. **Scope:** movie or season; episodes are ignored, multi-season packs go to review.
4. **Variant:** the evidence projects onto the group's variant profile; missing evidence or ambiguity goes to review.
5. **Release identity:** the title, season and words of the name identify the release across sources, whatever their order, punctuation and spelling (`DD+` or `DDP`, `WEB-DL` or `WEBDL`).
6. **Trust:** each source has a mode — `trusted` completes claims, `review` waits for a manager's confirmation, `observe` records releases but never completes anything ([Sources](managers/sources.md)).
7. **Completion:** a matched sighting on a title with an active claim, published after the claim, completes it.

Managers see everything the matcher couldn't settle in the [review queue](managers/review.md), with the reason. The full pipeline is the [release source contract](../reference/contracts/release-source.md).

## Sources

A **release source** is an adapter for one tracker, running as its own process and talking to Enc0re over HTTP with a token a manager issued once. Enc0re stays tracker-agnostic: the adapter reports sightings, the core does all matching. Groups write their own adapters — the [extension guides](../extensions/index.md) show how, with a reference adapter and a test kit.

## Roles

| Role | Can |
| --- | --- |
| **Member** | Browse, search, claim, renew, release and delete their own claims; history, inbox, lists; account settings (2FA, API tokens, appearance). |
| **Manager** (staff) | Everything a member can, plus: the review queue, manual completions (unless restricted to administrators), extending and editing others' claims, blocks and moderation, sources (read), members and invites, the activity log, settings overview and jobs. |
| **Admin** | Everything, plus: group settings, variant profile, release matching, appearance, module toggles, role changes and deactivations, source create/rotate/delete, jobs "Run now". The group always keeps at least one active Admin. |

Staff-only pages sit under **Manage**; members who open them see "Staff only". Admins can hide optional navigation links.

## Optional modules

Four features are off by default and turn on under **Settings → Modules** (or activate themselves): the [forum](modules/forum.md), [tools](modules/tools.md), [contribution](modules/contribution.md) points, and [tracker requests](modules/requests.md) (which appear when a source starts sending them). Everything else in this guide works without them.

## Next

- Using Enc0re as a member: [Browse and claim](members/browse-and-claim.md), [My claims](members/my-claims.md), [Account](members/account.md).
- Running a group: [managers](managers/dashboard.md) and [operations](../operating/installation.md).