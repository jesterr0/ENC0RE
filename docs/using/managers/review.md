# Review queue

The matcher settles most sightings on its own; what it can't, it sends here with a reason. **Releases → Review** (`/releases/review`) is the staff's queue, filterable by source and status: **Needs review**, **Waiting for worker**, **Matched**, **Ignored**, **Dismissed**, **All**.

## The actions

| Action | What it does |
| --- | --- |
| **Confirm** | Vouch for a sighting from a `review`-mode source: it is recorded and matches as if its source were trusted, completing claims where it fits. |
| **Resolve** | Say what the release is, where matching couldn't tell: its **variant** (an ambiguous variant, missing evidence, or one that fits nothing; the variants that fit the name come first) with any cut or extra, its **title** (no usable external ID, an IMDb ID the catalog doesn't know, IDs that disagree), or its **season** (unknown scope, or a scope conflict; a movie title settles it as a movie). It confirms the sighting and matches it again at once, completing an active claim that fits. Not offered for sightings from an observe-only source, which never complete claims. The answer stays with the sighting through later re-matches and profile changes, until the source changes the item. |
| **Clear resolution** | Forget a resolution and the confirmation it brought (a confirmation made before it stays); the sighting is matched again at once as its source sent it. |
| **Complete** | Complete a claim **by hand**: a required reason, optionally tied to the sighting (or to no release at all). Use it for encodes that never appear as a release, or when matching can't settle it. The claim's completion records you as the actor. |
| **Dismiss** | Ignore the sighting: it leaves the queue and never matches. |
| **Rematch** | Run the matcher on it again — after a variant profile change, a parser fix, or a settings change. |

What lands in review, and why:

- **Review-mode sources**: every sighting (`untrusted_source`) until confirmed.
- **No group tag / group tags unset**: the name or evidence doesn't carry one of the group's tags — or the group hasn't set which tags are its own yet ([release matching](settings.md)).
- **No usable external ID**, an IMDb ID the catalog doesn't know, or IDs that disagree.
- **Ambiguous variant** (several fit), **missing evidence** (a profile attribute the sighting doesn't mention and that has no default), **two named cuts**.
- **Multi-season packs**, scope conflicts, **unknown scope**.
- **Tolerance window**: a release published around the claim's creation time.
- **Release conflict**: a name already matched to different work.
- **Stale resolution**: a manager resolved the release to a value the variant profile no longer has; resolve it again.

The reason codes are what the queue and the API show; the full pipeline is [explained in concepts](../concepts.md#sightings-releases-and-matching) and the [release source contract](../../reference/contracts/release-source.md).

## Claim completion requests

Members can request completion for their own active claims. Under **Claim completion requests**, review the member’s reason and optional release link. **Approve** completes the claim and records you as the actor. **Decline** sends your reason to the member’s Inbox and leaves the claim active.

Managers and administrators can decide requests by default. Administrators can restrict manual completion and request review to administrators in **Settings → Releases**.

## Unmatched requests

**Releases → Unmatched requests** (`/releases/requests`) holds tracker requests ([Requests module](../modules/requests.md)) the matcher couldn't place: no usable ID, an unknown season, a scope the group doesn't claim, a variant the profile doesn't have. Managers **set the title/season** or **dismiss** each one. A dismissed request comes back if the tracker changes it.

## Outdated variants

Claims whose variant no longer fits the current [variant profile](settings.md) show up here too, with their oldest age on the [overview](dashboard.md), so a profile change doesn't leave stale claims hanging.