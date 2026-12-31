# Group settings

The admin's configuration pages, under **Manage → Settings**. Everything here is an instance setting; the same values appear in [configuration.md](../../operating/configuration.md) with their environment variables.

## Group rules

**Settings** (`/settings`) decides who claims what and how:

- **Scopes and durations**: which scopes the group claims (movies, seasons), **Days until a claim expires**, and **Reminder, days before expiry**. See [Changing how long claims last](#changing-how-long-claims-last).
- **Existing-release rule**: what happens when a release already exists for what a member wants to claim (warn, allow, block).
- **Active-claim limit**: how many claims one member may hold at once.
- **Sign-in**: the two-factor policy — off, staff, or everyone ([Account](../members/account.md#two-factor-login)).
- **Navigation** controls which header links show. Admins can hide optional links for everyone, managers included (suggestions, requests, history, contribution, releases, stats, forum, lists, tools). Browse and My claims always show. Hidden pages still open by URL.

### Changing how long claims last

A new lifetime applies to claims made or renewed after you save it:

- **Shorter or longer**: active claims keep the deadline they have. Each picks up the new lifetime the next time its owner renews it.
- **Emptied (claims never expire)**: active claims lose their deadline too, so none of them expire later and their **Renew** and **Extend** buttons go away. Setting a lifetime again later doesn't bring the old deadlines back: active claims get one when their owner renews them.

## Variant profile

**Settings → Variants** (`/settings/variants`) defines the group's [variants](../concepts.md#variants-and-qualifiers): the attributes (resolution, dynamic range, custom ones), their values and cascades, the claimable combinations, and the qualifiers (`cut`, `extra`) with their values. Built with:

- the **"Try a release name" tester** — run a real release name through the parser and see the variant it produces, before rolling the profile out;
- a list of **claims needing review** after a profile change — re-match or dismiss them from the [review queue](review.md).

**Layers.** An attribute value can *carry* others of the same attribute: Dolby Vision carries HDR10 (its base layer), and Dolby Vision / HDR10+ carries both. When a release names several values, it matches the one that carries all the others: `DV HDR` is Dolby Vision, never HDR10, and `DV HDR10+` is Dolby Vision / HDR10+. If none of the named values carries the rest, it matches the profile's only value that carries them all. Open claims don't change how a name is read. Set them under **Layers** in each attribute; the dynamic range preset comes with HDR10+ and Dolby Vision carrying HDR10, and Dolby Vision HDR10+ carrying both. A profile without a combined value can't tell `DV HDR10+` apart: such a release goes to review, or counts as whichever of the two the group claims.

Changing the profile re-matches live requests, waiting sightings, and recorded releases whose name now reads as another variant the group claims (a cut added later, say). Dropping a variant leaves its recorded releases alone; claims whose variant no longer fits surface for review. The qualifier model is [decision 0003](../../reference/decisions/0003-variant-qualifiers.md), custom cut values [decision 0006](../../reference/decisions/0006-custom-qualifier-values.md).

## Release matching

**Settings → Releases** (`/settings/releases`, admin): the group's **tags** — the release-group tags the matcher accepts — plus parsing options, and the TMDB-Service **catalog copy** the worker keeps in sync. Until tags are set, every sighting goes to review (`group_tags_unset`), so nothing completes by accident. **Names without a group tag** decides what a name with no tag at all does: **Send to review** (the default: it may be the group's, mistyped) or **Ignore** (the group always tags its releases, so an untagged name is someone else's). Changing it matches what waits in review, and what was ignored, again.

## Jobs

**Settings → Jobs** and the [overview](dashboard.md) cover scheduled work: catalog refresh, source jobs, worker status, and (admins) "Run now".

## Modules

**Settings → Modules** toggles the optional features — [Contribution](../modules/contribution.md), [Tools](../modules/tools.md), [Forum](../modules/forum.md), and the open-requests strip. Contribution, Tools and Requests cards are admin-only; the Forum card is also available to staff once the forum is on. Off means hidden and blocked, with the data kept.

## Moderation

**Settings → Moderation** covers the group's guard rails:

- **Member labels** ([explained with members](members.md#member-labels)).
- **Blocked titles**: blocks on new claims, whole-title or per-season, each with a reason shown to members. Managers manage them from the title page too.
- **Suggestion removals**: members can ask to hide a suggestion; staff review the pending requests.

## Appearance

**Settings → Appearance** (`/settings/appearance`, admin): the group's branding — logo, favicon, sign-in background, color palette, site CSS — the built-in themes, and the policy on members' personal CSS. All within the layering rules of [theming](../../operating/theming.md), so site, theme and personal CSS win over component styles.