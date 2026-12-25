# 0003: Variant qualifiers (cuts and extras)

Status: **accepted** (owner approved the scope in outline, 2026-12-03; built 2026-12-03). Scope: the variant and qualifier rules, as used on the [concepts](../../using/concepts.md) page.

## Decision

A variant profile has two kinds of attribute:

| Kind | Example | Rule |
| --- | --- | --- |
| **Base** (`attributes`) | resolution, dynamic range | Every enabled variant sets one value for each. The 64-variant cap applies to these only. |
| **Qualifier** (`qualifiers`) | cut, extra | Optional. A claim or release carries at most one value of each qualifier, or none. Never enumerated. At most 4 qualifiers of up to 64 values. |

1. **Keys.** A qualifier with a value joins the `variant_key` like any attribute (`cut=directors|res=2160p`); without one it is left out. A plain variant's key never changes, so existing claims and releases keep theirs, and "2160p · Director's Cut" is a unit of work separate from "2160p".
2. **Values.** Each qualifier value has a key, a label, and aliases. The default parser matches the label and the aliases as whole words, ignoring case, apostrophes and punctuation ("Director's.Cut" = "directors cut"), longest spelling first. A profile's qualifier replaces the parser's built-in pattern list for that key; profiles that keep `cut` as a base attribute still get the built-in cut list. Since decision 0005, attribute values have aliases too.
3. **Seed.** Settings → Release variants offers two preset lists a manager adds with one click and edits: **Cut** (guessit's editions: Theatrical, Extended, Director's Cut, Director's Definitive Cut, Alternative Cut, Unrated, Uncut, Uncensored, Ultimate, Special, Collector's, Deluxe, Limited, Criterion, Festival, Fan Edit) and **Extra** (IMAX, Open Matte, Remastered, Restored). No profile gets qualifiers automatically, on upgrade or on a new install: adding them changes what a release name means, so it is the manager's call.
4. **Matching.** Base attributes match as before. Qualifiers must match exactly: a Director's Cut release never completes a plain claim, and a plain release never completes a Director's Cut claim. No qualifier in the name means none. Two values of one qualifier → review (`ambiguous_variant`). A value the profile doesn't list (sent by an adapter) fits nothing (`variant_not_claimable`). The release source contract has an `extra` evidence field next to `cut`.
5. **Profile changes.** A qualifier value or a whole qualifier that an active claim uses and the new profile drops sends the claim to the existing re-key review (`not_in_profile`); it is never cancelled, and a release keyed with it keeps its key instead of merging into the plain variant. Applying a profile now also sends sightings in review and ignored ones back to matching.
6. **Claim form.** Pick the base variant as before, then optional qualifiers from short dropdowns ("Cut: None"). The API takes `qualifiers` (`{"cut": "directors"}`) on `POST /api/claims` and repeated `qualifier=cut=directors` on `GET /api/claims/check`; a full key in `variant_key` works too.
7. **Browse and Suggestions** stay on base variants. The title page lists qualified claims and releases under their base variant's cell. The members' release list filter by a base variant also finds its qualified releases. The read API lists qualified variants on `/titles` where a claim or release has one.

## Re-releases (Repack, Proper)

No attribute. A member claims the variant after the original release exists (the existing-release rule warns; they confirm). The repack is published after the claim, has a different release name, and completes it by chronology, like any release; the original never does (`predates_claim`). Proven by `tests/test_qualifiers.py::test_repack_completes_by_chronology`.

The claim can carry a public label ([decision 0007](0007-claim-public-label.md)) to tell members it is a repack.

## Not done (out of scope)

Several values of one qualifier on one release (IMAX and Open Matte together, if both were in one list); per-qualifier claim limits; qualifiers in Browse availability or Suggestions.
