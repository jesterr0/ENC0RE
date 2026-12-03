# Enc0re project plan

**First release goal.** A group can install the platform, configure the releases its members can claim, connect a tracker adapter it maintains, and upgrade the core while keeping its adapter, settings, and history. The primary member workflow is to find a title, declare work in progress, and have the claim cleared automatically when the matching release appears.

**Status.** Milestones 0–4 and the design pass are done; `v0.1.0` was released 2026-12-03. Next is the generic core work that lets groups adopt Enc0re (claim events, API tokens, observe-only sources, variant qualifiers, a contribution module, member labels): scope notes in `docs/scope/`. The product is named **Enc0re**. The codebase is fully group-agnostic. It contains no group names, group-specific tracker code, or group-specific imports.

**How to read this plan.** Items in the decision tables are settled unless they appear under [Open questions](#open-questions). Do not build anything listed under [Not in the first release](#not-in-the-first-release). When a requirement is unclear, stop and add it to Open questions instead of choosing silently.

## Product and installation decisions

| Area | Decision for the first release |
| --- | --- |
| Deployment | One group per installation. Publish a common upstream application image and a Compose setup. Several installations can share metadata services while maintaining independent members, rules, releases, and claims. |
| Application | FastAPI backend, SvelteKit frontend built with the static adapter, PostgreSQL, SQLAlchemy, and Alembic. Serve the built frontend and API under one origin. Use one backend codebase with web and worker entry points. |
| Tooling | Python 3.12 or later managed with uv. Node LTS with pnpm. Pin versions in lockfiles. Ruff for Python lint and format. Pytest against a real PostgreSQL instance, not SQLite. |
| Auth and identity | Local accounts with username and password, hashed with Argon2. Members join through manager-issued invite links. Use server-side sessions in an HttpOnly, SameSite=Lax cookie with CSRF protection on state-changing requests. A first-run setup command or screen creates the initial manager account and is disabled once one exists. Password resets use one-time links that a manager issues, the same mechanism as invites. The first release sends no email. Keep the identity layer behind an interface so an OIDC or Discord login can be added later without changing member records. |
| Catalog | Use TMDB-Service for the populated movie and TV catalog. Support an existing service or one started with the deployment. Changes to its public read interface can be made in its own repository. |
| IMDb | Not a dependency. The core stores IMDb IDs that TMDB-Service provides and links to IMDb pages. IMDb-Service is dropped from the plan (2026-12-02): IMDb's non-commercial dataset terms bar repurposing the data into an online database beyond individual personal use, so group sites cannot serve it to members. Extra metadata (ratings, search) gets its own planned milestone when needed, with a source whose license allows that use. IMDb's datasets would need an IMDb license whoever ingests them. |
| Claim scope | Movies and individual seasons. A group chooses the supported scopes and release variants. Reserve a path for a future episode capability. Expose it only once creation, matching, and overlap rules support it end to end. |
| Customization | Every group runs the same upstream code. Managers set group rules and branding in the UI, stored as instance settings: site name, logo, favicon, and a light and dark color palette. Uploaded images live in a media volume, served from the same origin. Optional `ENC0RE_BRANDING_*` environment variables seed the initial branding on first run, and UI changes override them. Tracker integrations are always separately installed extension packages. No group names, tracker-specific rules, or group-specific code live in this repository. |

## Not in the first release

Do not design for these beyond what is noted. Each needs its own scope document before work starts.

- Episode claims. Keep only the reserved path described above.
- Leaderboards, rewards, or credit for anything other than completed claims. The **contribution module** (points from completed claims, an active window and a minimum) is now planned as an optional core module: owner approved 2026-12-03, scope in `docs/scope/contribution.md`.
- Multiple groups in one installation.
- The optional site modules (Tools, News, Forum) until milestone 2 passes.
- Group-specific adapters, data imports, or site migrations. These are out of scope for the project entirely, not deferred. Each group builds its own adapter against the extension interface.
- External login providers. Only the extension point in the identity layer.
- Outbound member notifications such as email or Discord, including self-service password reset by email. In-app notices and manager-issued reset links only. Mail or Discord can arrive later as notification channels on the milestone 3 event system.

## Member and manager workflows

1. **Find work.** Browse or search without already knowing a title. Start with media type, genre, year, and release availability. Support stable sorting and pagination. A movie result shows variants. A series opens to seasons and their variants. Show the state and owner of active work where members make the claim decision.
2. **Claim work.** Pick one supported variant for a movie or season. Show the exact scope before confirming. If another member claims it concurrently, return the current state and owner. If an eligible release for that variant already exists, show it on the form and apply the group's existing-release rule (warn or block, default warn). A member cannot exceed the group's active claim limit. A canceled claim releases the variant and retains its history.
3. **Keep a claim alive.** If the group sets a claim lifetime, a claim expires when it passes that age without renewal. The member sees an in-app notice before expiry and can renew it. A manager can extend or release any claim and must record a reason. Expiry releases the variant and retains history exactly like cancellation.
4. **Complete work.** The worker records an incoming tracker sighting. An eligible sighting with a unique match closes the claim. The member can inspect the release, source, and time that completed it. A season pack and a single episode have distinct scopes even when the installation accepts season claims only.
5. **Discover suggestions.** Use the Browse query and result components with claimable work selected by default. A completed 1080p season can still appear for a claimable 2160p variant. A member can hide a suggestion and undo it. Use the same eligibility calculation when displaying and accepting a claim.
6. **Operate the site.** Managers control membership, invites, permissions, enabled variants, claim limits and lifetime, trusted completion sources, and optional modules. Give them a view of last successful tracker updates, failed deliveries, and ambiguous matches. Record the actor and reason for manual completion or correction.

## Data ownership and rules

| Record | Owner and purpose |
| --- | --- |
| Catalog title and seasons | TMDB-Service owns catalog metadata. Identify a title by media type and TMDb ID. Store the season number explicitly. Keep known external IDs and enough display metadata locally to read claim history during a catalog outage. |
| Release variant and group policy | The claims database owns supported scopes and meaningful variant attributes, such as resolution, dynamic range, cut, localization, or re-release number. A versioned profile defines which values distinguish claimable releases. The form, uniqueness check, and matcher use that definition. |
| Claim and history | Store the member, title identity, scope, normalized variant, profile version, creation time, last renewal time, state, and outcome. States are `active`, `completed`, `canceled`, and `expired`. Changes to group rules apply prospectively by default. |
| Claim uniqueness | Each claim stores a `variant_key`: a canonical string built from the claimable attributes of the profile version in effect when the claim was made. Enforce one active claim per (media type, TMDb ID, season, `variant_key`) with a partial unique index on active claims. When a profile change alters which attributes are claimable, a migration step recomputes keys for active claims and reports any that now collide for manager review. It never cancels a claim on its own. |
| Release and sighting | A release is the work observed. A sighting records where and when it appeared, its source-native ID, raw release name, identifying attributes, and any external IDs. Several sources may report the same release. Preserve their observations independently so a later trusted sighting can trigger completion. |
| Completion and delivery | Link each automatic completion to the claim, release, sighting, and match reason. Commit the state transition and pending event together. The worker retries delivery using a stable event ID so a notification failure cannot reopen or complete a claim twice. |

### Matching behavior

- **Parsing.** The core ships a default release-name parser that turns a raw name into variant evidence (group tag, resolution, dynamic range, cut, scope). An adapter may submit its own structured evidence instead, which takes precedence. Both paths produce the same normalized evidence type, and the sighting keeps the raw name so it can be reparsed after a parser fix.
- **Checks.** Check group identity, trusted source, media identity, scope, variant, and chronology. Use the release's reported publication time to distinguish old uploads from work completed after a claim. Record ingestion time separately. Allow a configurable tolerance window for clock and timezone error. Sightings that fall inside the window go to review instead of completing.
- **Unresolved cases.** Treat missing or conflicting evidence as unresolved. An episode release cannot complete a season claim. Several plausible cuts must stay open for review. If a tracker corrects an external ID, retain the correction and retry the unresolved match.
- **Replay.** Handle replay at two levels. Reprocessing the same source item updates its sighting. Concurrent sightings of the same release can produce at most one completion for the claim.
- **Availability.** Availability describes the configured variant and sources the group tracks. Define which sightings count as an existing release for Suggestions and the claim form separately from which sources may close a claim. Use the same definitions on Browse, Suggestions, and the claim form.

## Catalog and performance investigation

The first technical question is how to combine a shared catalog with installation-local claim and release states. Filtering an already paginated catalog page can hide eligible work and produce incorrect totals.

Run this as a time-boxed spike before building the full scaffold. Spike code may be thrown away. The written result is what carries forward.

1. Assemble a representative catalog and local claim/release distribution. Include movie and series IDs with the same numeric value, large genres, multi-season shows, and seasons with mixed variant availability.
2. Compare a read-only catalog query that can join local availability in the supported deployment topology with a small, indexed local projection synchronized from a versioned TMDB-Service read interface. Test an externally hosted mirror as well as the bundled topology. Separate PostgreSQL databases cannot be joined as ordinary local tables.
3. Measure common and worst-case filters over multiple pages. Record dataset size, query plan, rows examined, response time, and freshness after a new claim or sighting. Prefer the simplest option that gives correct pages and acceptable measured latency. Keep heavy catalog queries out of the claim-write transaction.
4. Document the selected interface, its required TMDB-Service version, and any changes needed in that repository. Define behavior during first sync, a failed refresh, and provider downtime. Existing claims with sufficient local matching evidence must remain usable.

Write the result to `docs/decisions/0001-catalog-boundary.md` with the measurements. Use SQLAlchemy for normal transactions and queries. Keep parameterized raw SQL near the feature that owns it when it expresses a bulk operation or hot query more clearly. Add indexes against measured access patterns.

## Extension contract and upgrades

The initial public extension interface covers **release sources** and **post-completion consumers**. Ship a small reference adapter with synthetic input as a separately installable package. A group should be able to implement its own tracker without editing the application, creating core tables, or accessing private ORM models.

Draft the release source and completion consumer interfaces at the start of milestone 3 and build the reference adapter against them only. Milestone 4 stabilizes and documents them.

| Interface | Responsibility |
| --- | --- |
| Package registration | Declare a stable extension ID, supported core interface versions, configuration fields, and provided capabilities. Load explicitly enabled packages. Report incompatible versions during upgrade checks. Document how to pin the core and extension packages in the operator's deployment. |
| Release source | Poll or receive tracker records and submit sightings with a raw release name and, optionally, structured variant evidence. Define source IDs, reported dates, scope, external IDs, and evidence fields. Record a polling checkpoint only after the batch is durably accepted. |
| Completion consumer | Subscribe to versioned completion events. Document event IDs, retry behavior, and possible redelivery. Keep credentials and consumer-specific delivery state separate from claim records. |
| Extension-owned changes | Extensions own their settings and any private storage and migrations. The core owns claim mutations and the public event schema. Specify compatibility and deprecation windows before publishing the first stable interface. |

**Request sources (milestone 5).** A third interface, added after the release source interface has been proven and published. A request source polls a tracker's request list and submits normalized requests: source ID, title identity or external IDs, scope, requested variant when known, and request time. It reuses the release source machinery: checkpoints, external-ID resolution, and replay handling. Requests are read-only signals. Browse and Suggestions show a "Requested" badge and filter, a request is marked fulfilled when a matching release is sighted, and requests that resolve to no catalog title go to operator review. Requests never create or change claims. The interface is additive (a minor version of the extension contract), so adapters written for the first stable contract keep working.

Treat installed Python extensions as trusted server software. Keep credentials in deployment secrets. Use extension-specific credentials for external services and keep secrets out of event payloads and operator logs. Publish a compatibility test suite for independently maintained adapters.

## Optional site modules

Groups can enable these independently. Keep membership, permissions, and navigation shared. Disabling a module hides its navigation and blocks its endpoints while retaining its data. These are candidate modules after the claims workflow works. A forum is optional in both the product and the delivery schedule.

| Module | Initial scope | What demonstrates it works |
| --- | --- | --- |
| Tools | Manager-maintained tool directory with download links, release versions, changelogs, and important-update notices. Track member acknowledgment for groups that enable it. | A manager publishes a new version. Members can find its download and changes. Acknowledging an earlier version leaves the new notice visible. |
| News | Authorized staff draft, preview, and publish announcements. Display published posts on the site with author and timestamp. | A draft stays private until publication. A group can disable News without affecting claims. |
| Basic forum | Categories, topics, replies, and moderation permissions. Include locking and pinning topics. | Members can discuss a release and moderators can lock a topic. Permissions apply to both the page and API. |

**Owner, 2026-12-03:** News is folded into the forum (a news category there) rather than a module of its own; Tools comes first (gap G7, `docs/scope/tools.md`).

Use Tools and News to learn which module interfaces actually need to be public. Document stable interfaces before asking third parties to rely on them. An initial tracker extension API does not imply that every internal screen or database table is supported for extension use.

## Testing expectations

Every milestone's exit check must be covered by automated tests that run in CI against PostgreSQL.

- **Concurrency.** Parallel claim attempts on one variant produce exactly one active claim. Parallel sightings produce at most one completion.
- **Matcher.** Table-driven cases for season pack vs. episode, ambiguous cut, untrusted source, old upload, tolerance window, and corrected external ID.
- **Idempotency.** Replaying a source batch or restarting the worker mid-batch leaves the same final state.
- **Permissions.** Each endpoint is checked for member, manager, and anonymous access, and disabled modules return the blocked response.
- **Upgrade.** Migrations run from the previous released version with representative data.

## Delivery milestones

| Order | Deliverable | Exit check |
| --- | --- | --- |
| 0. Catalog spike | Time-boxed query experiment described above. | `docs/decisions/0001-catalog-boundary.md` records the chosen boundary, measurements, and required TMDB-Service version. |
| 1. Scaffold | Web app, worker entry point, frontend, schema migrations, auth with first-run setup, local Compose deployment, CI, and the chosen catalog boundary. | A clean installation creates its first manager and connects to TMDB-Service. A multi-page availability query returns correct results for both movies and seasons. |
| 2. Member workflow | Invites, group settings, branding (name, logo, favicon, palette), catalog UI, Suggestions, variant rules, claim creation, limits, expiry, renewal, cancellation, and history. | Competing claims yield one owner. Separate variants remain independently claimable. Season-only rules, claim limits, and the existing-release rule apply in the UI and API. An expired claim frees its variant and keeps its history. |
| 3. Release automation | Release source and consumer interface drafts, sightings, default parser, matching, completion transactions, operator review, background retries, and independent reference adapter. | An eligible season pack completes a season claim exactly once. A single episode, ambiguous variant, untrusted sighting, or tolerance-window sighting leaves it open. Restarting a worker or replaying input preserves the outcome. |
| 4. Distribution and upgrades | Versioned packages and images, install guide, configuration reference, extension guide, backup and restore procedure, and upgrade compatibility tests. | Install an extension outside the core checkout, create a claim, upgrade the core, and complete it through the same extension. Verify settings and prior history survive. |
| 5. Request sources | Request source interface (minor contract version), request storage, Browse and Suggestions badge and filter, fulfillment on matching sighting, operator review for unresolved requests, and a reference request adapter with synthetic input. | An adapter installed outside the core submits requests. They appear on the matching movie or season, a matching release marks them fulfilled exactly once, an unresolvable request appears in review, and replaying input changes nothing. Adapters built only against the milestone 4 contract still load. |
| 6. Optional modules | Sequence Tools, News, and Forum by demand. | Each enabled module passes its own workflow check. |

## Public release gate

A fresh operator can follow published instructions to install the platform, configure the group, browse the catalog, claim a season, automatically complete it through an independently installed adapter, inspect the completion evidence, and upgrade with data and customization intact. Run this scenario against an actual PostgreSQL installation and a populated catalog. Confirm redistribution rights for reused components before publication.

## Open questions

The owner answers these. Until then, build with the stated default.

None open (2026-12-02).

### Decided (owner, 2026-12-02)

| Question | Decision |
| --- | --- |
| Application name. | **Enc0re** (owner, 2026-12-02). Renamed throughout in milestone 4.1: CLI `enc0re`, Python package `enc0re`, environment prefix `ENC0RE_`, entry-point group `enc0re.extensions` (4.3). "Claim" stays the domain word. |
| Season numbering that differs from TMDB. | A season number is the release's numbering (as in release names and UNIT3D's `season_number`); members may claim a season TMDB doesn't list; TMDB's seasons, plus season-style episode groups stored by TMDB-Service, are only suggestions. No per-series configuration. See `docs/decisions/0002-season-numbering.md`. |
| Repository license. | MIT. The upstream repository will live under github.com/jesterr0 and stays private for now; named after the application (Enc0re). |
| Default claim lifetime and reminder lead time. | No expiry by default. Managers can set a lifetime (and the reminder, 3 days by default) in Settings. |
| Default active claim limit per member. | No limit by default. Managers can set one in Settings. |
| Existing-release rule default. | Warn and allow: the claim dialog lists the existing releases and the member confirms. Managers can switch to block. A release from before the claim never completes it; only a manager can complete it by hand. |
| Chronology tolerance window. | 0 by default. Sources send timestamps with an offset (UTC is easiest), so a release published after the claim completes it at once. Managers can widen it in Settings for a source with unreliable clocks. |
| What happens before a manager sets the group's release tags (`matching.group_tags`)? | Every sighting goes to review; nothing completes automatically until the site is set up. |
| Do sightings from an enabled but untrusted source count as an existing release (Browse, Suggestions, claim form)? | No. They wait in the review queue until a manager confirms them (or, later, another confirmation path such as an API). A confirmed sighting is matched as if its source were trusted. Marking a source trusted re-matches its waiting sightings. |
| Do sightings from an observe-only source count as an existing release? (2026-12-03, G2) | Yes. They pass the same group and identity checks; they never complete a claim and never go to review. |
| A trusted sighting published before the claim (earlier than creation minus the tolerance). | Recorded as a release; the claim stays open, no review item. |

**Next implementation task:** run milestone 0. Exercise the query "show seasons in this genre that still need an unclaimed 1080p release" against a representative catalog. The result determines the data boundary before the team commits to the scaffold and a full browse UI.
