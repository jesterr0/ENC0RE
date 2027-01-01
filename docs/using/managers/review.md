# Review queue

The matcher settles most sightings on its own; what it can't, it sends here with a reason. **Releases → Review** (`/releases/review`) is the staff's queue, filterable by source, status (**Needs review**, **Waiting for worker**, **Matched**, **Ignored**, **Dismissed**, **All**), reason (with a count for each) and name.

## The actions

| Action | What it does |
| --- | --- |
| **Confirm** | Vouch for a sighting from a `review`-mode source: it is recorded and matches as if its source were trusted, completing claims where it fits. |
| **Resolve** | Say what the release is, where matching couldn't tell: its **variant** (an ambiguous variant, missing evidence, or one that fits nothing; the variants that fit the name come first) with any cut or extra, its **title** (no usable external ID, an IMDb ID the catalog doesn't know, IDs that disagree), or its **season** (unknown scope, or a scope conflict; a movie title settles it as a movie). It confirms the sighting and matches it again at once, completing an active claim that fits. Not offered for sightings from an observe-only source, which never complete claims. The answer stays with the sighting through later re-matches and profile changes, until the source changes the item. |
| **Clear resolution** | Forget a resolution and the confirmation it brought (a confirmation made before it stays); the sighting is matched again at once as its source sent it. |
| **Complete** | Complete a claim **by hand**: a required reason, optionally tied to the sighting (or to no release at all). Use it for encodes that never appear as a release, or when matching can't settle it. The claim's completion records you as the actor. |
| **Dismiss** | Ignore the sighting: it leaves the queue and never matches. |
| **Rematch** | Run the matcher on it again — after a variant profile change, a parser fix, or a settings change. |

## Acting on many at once

**Act on all…** applies one action to every sighting the current filters select, not only the page shown: pick a reason, a source and some name text (`DVD5`, `Remux`) to narrow it first. It shows how many sightings the action will touch before you confirm, and refuses if that number changed in the meantime (new sightings arrived, the worker matched some). Each run is one entry in the [activity log](logs.md).

| Bulk action | What it does |
| --- | --- |
| **Dismiss all** | As **Dismiss**, with one optional note for all of them. |
| **Match all again** | As **Rematch**; the worker matches them on its next passes. |
| **Resolve all** | As **Resolve**, for the variant only (title and season differ release to release): pick the attributes, say 1080p and SDR, for old releases whose names never said them. It confirms them, and the worker matches them again, completing active claims that fit. |

A sighting that completed a claim is never touched; **Resolve all** skips observe-only sources, and withdrawn sightings are not matched again.

## Staff alerts

With a staff chat consumer ([operator events](../../reference/contracts/completion-event.md#operator-events)), the worker announces each sighting that newly needs review, once matching has caught up. A sighting is announced once per reason: a re-match that leaves it in review for the same reason (after a profile or settings change) is quiet. When more than 5 arrive at once, staff get one summary with counts by reason and source instead of a message each.

What lands in review, and why:

- **Review-mode sources**: every sighting (`untrusted_source`) until confirmed.
- **No group tag / group tags unset**: the name or evidence carries no group tag at all — or the group hasn't set which tags are its own yet ([release matching](settings.md)). A group that always tags its releases can set **Names without a group tag** to **Ignore**, and untagged names never reach the queue.
- **No usable external ID**, an IMDb ID the catalog doesn't know, or IDs that disagree.
- **Ambiguous variant** (several fit), **missing evidence** (a profile attribute the sighting doesn't mention and that has no default), **two named cuts**.
- **Multi-season packs**, scope conflicts, **unknown scope**.
- **Tolerance window**: a release published around the claim's creation time.
- **Release conflict**: a name already matched to different work.
- **Stale resolution**: a manager resolved the release to a value the variant profile no longer has; resolve it again.

The reason codes are what the queue and the API show; the full pipeline is [explained in concepts](../concepts.md#sightings-releases-and-matching) and the [release source contract](../../reference/contracts/release-source.md).

## Claim completion requests

A red count on **Manage** and on the **Review** tab shows while a request waits. Sightings that need review count there too, in grey when nobody is waiting on a request.

Members can request completion for their own active claims. Under **Claim completion requests**, review the member’s reason and optional release link. **Approve** completes the claim and records you as the actor. **Decline** sends your reason to the member’s Inbox and leaves the claim active.

Managers and administrators can decide requests by default. Administrators can restrict manual completion and request review to administrators in **Settings → Releases**.

## Unmatched requests

**Releases → Unmatched requests** (`/releases/requests`) holds tracker requests ([Requests module](../modules/requests.md)) the matcher couldn't place: no usable ID, an unknown season, a scope the group doesn't claim, a variant the profile doesn't have. Managers **set the title/season** or **dismiss** each one. A dismissed request comes back if the tracker changes it.

## Outdated variants

Claims whose variant no longer fits the current [variant profile](settings.md) show up here too, with their oldest age on the [overview](dashboard.md), so a profile change doesn't leave stale claims hanging.