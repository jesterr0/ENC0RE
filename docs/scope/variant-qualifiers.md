# Scope: variant qualifiers (cuts and extras)

Status: **built** 2026-12-03, as `docs/decisions/0003-variant-qualifiers.md`.

What differed from this note when built:
- Qualifiers are seeded as two **preset lists** (Cut, Extra) the manager adds in one click, not put into any profile automatically (on upgrade that would change what existing release names mean). guessit's IMAX, Remastered and Restored went to Extra with Open Matte, so "Extended IMAX" is one cut plus one extra rather than two cuts.
- Ambiguous common words are seeded only in their longer form ("Special Edition", "Limited Edition", "Fan Edit", "Festival Cut"), so a title word like "Limited" doesn't read as a cut.
- Release source contract went to 1.2 for `extra`; the read API to 1.2 (qualified variants on `/titles`, base variant filter on `/releases` finds qualified releases).
- Applying a profile now re-matches sightings in review and ignored ones.

## Problem

A variant profile lists every claimable combination explicitly: each variant sets one value for every attribute, capped at 64 variants (`enc0re/variants.py`). That fits resolution × dynamic range. It doesn't fit cuts and extras: a group that claims "2160p DV, Director's Cut, IMAX" would need every base variant × every cut × every extra listed, which passes the cap quickly and makes the claim form a wall of choices.

Research (2026-12-03): UNIT3D has no cut or edition field (only the torrent name). guessit's editions: Collector, Special, Director's Definitive Cut, Criterion, Deluxe, Limited, Theatrical, Director's Cut, Extended, Alternative Cut, Remastered, Restored, Uncensored, Uncut, Unrated, Festival, IMAX, Fan, Ultimate. Owner, 2026-12-03: a manager-edited list is fine, seeded from common sources.

## Proposal

Two kinds of profile attribute:

| Kind | Example | Rule |
| --- | --- | --- |
| **Base** (today's attributes) | resolution, dynamic range | Each enabled variant sets one value for every base attribute. The 64-variant cap applies to these only. |
| **Qualifier** (new) | cut, extra | Optional. Any variant may carry at most one value of each qualifier, or none. Not enumerated, no cap on combinations. |

- **Keys.** A qualifier with a value joins the `variant_key` like any attribute (`cut=directors|dr=dv|res=2160p`); with no value it is left out. So the plain variant's key is unchanged, existing claims and releases keep their keys, and "2160p DV Director's Cut" is a separate claimable unit from plain "2160p DV".
- **Values.** Each qualifier value has a key, a label and name aliases the default parser matches on (`directors` ← "Director's Cut", "Directors.Cut", "DC" if the manager adds it). The seed list: guessit's editions plus Open Matte. Managers add, rename and remove values in Settings → Variants; removing a value used by an active claim goes to the existing re-key review, never cancels.
- **Parsing.** The parser takes qualifier patterns from the profile instead of its hard-coded cut list. A release name with no qualifier token has no qualifier. An adapter may still send qualifier evidence explicitly (contract field names stay `cut`; add an optional `extra`, additive).
- **Matching.** Base attributes match as today. Qualifiers must match exactly: a Director's Cut release never completes a plain claim, and the reverse. Two qualifier values for one attribute in a name (e.g. two cuts) → review (`ambiguous_variant`).
- **Claim form.** Pick the base variant as today, then optional qualifiers from short dropdowns ("Cut: none ▾", "Extra: none ▾").
- **Browse and Suggestions.** Availability and suggestions stay on base variants without qualifiers (what "the 2160p DV release" means). Claims and releases that carry a qualifier show as extra rows under their base variant on the title page.

## Re-releases (Repack, Proper)

No attribute. A member claims the variant after the original release exists (the existing-release rule warns, they confirm). The repack is published after the claim, has a different release name, and completes it by chronology, like any release. A test proves it (claim after R; `R.REPACK` published later completes; R itself never does).

## Out of scope

Multi-value qualifiers (IMAX and Open Matte on one release); per-qualifier claim limits; qualifiers on base-variant availability.

## Tests

Key stability for existing claims; re-key when a qualifier value is removed; parser picks aliases from the profile; qualifier mismatch both directions; two cuts → review; repack chronology; claim uniqueness with and without qualifiers; upgrade from 0.1.0 with data.

## Estimate

3–4 days.
