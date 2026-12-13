# Members and invites

**Manage → Members** (`/members`) is the staff's people page. Most actions are manager-level; the destructive and administrative ones are admin-only.

## Invites

New members join through **invite links**, not open sign-up:

1. Create an invite: pick the role (**member** or **manager** — invites never carry Admin), an expiry (1–30 days) and an optional note.
2. Send the one-time link (`/join/<token>`); it works signed-out and creates the account with the invited role.
3. Pending invites are listed with their expiry and can be **revoked**.

Password resets work the same way: a one-time link (`/reset/<token>`) that sets a new password — two-factor codes are still asked.

### Password reset requests

A member who forgot their password can choose **Forgot your password?** on the sign-in page. Nothing is emailed: Admins see a count on **Manage → Members** in the header and a **Password reset requests** list at the top of the page, oldest first. For each one:

- **Issue reset link** creates the one-time link to send the member. Send it only through a channel you know is theirs: anyone can ask for any username.
- **Dismiss** closes a request the member didn't make (recorded in the [activity log](dashboard.md#activity-log)).

A request also closes when the member signs in, sets a new password, or is deactivated. Managers don't see requests, because only Admins can issue reset links.

## Day-to-day actions

| Action | Who | What it does |
| --- | --- | --- |
| Change role (member ↔ manager) | manager; admin changes involving Admins are admin-only | Sets what the member can do ([roles](../concepts.md#roles)). |
| Deactivate / reactivate | manager (admin for Admins) | Deactivation revokes sessions and API tokens immediately. The group keeps at least one active Admin. |
| Password reset | admin | Creates the one-time reset link to send the member. |
| Two-factor reset | manager | Turns the member's two-factor login off and signs them out everywhere (lost authenticator). |
| Remove avatar | manager | Clears their uploaded avatar. |
| API tokens | view: staff; revoke: admin | See a member's personal tokens and revoke them. |
| Activity links | staff | Jump to everything the member did in the [activity log](dashboard.md#activity-log). |

## Finding members

Above the member list, search by username (admins also match on email), filter by role, filter by label, by members who haven't signed in for 30, 90 or 180 days (never signed in counts), or by members whose two-factor login is required but off, tick **Hide deactivated** to drop deactivated accounts, and order by username, recent sign-in, most active claims or newest members. Members are never deleted: their claims are the group's history and feed contribution standing, so deactivating is the way to retire an account.

## Member labels

**Settings → Moderation → Member labels** defines manager-created labels shown next to usernames everywhere — "encoder", "tester", anything the group uses. Assignments live on the member; the label list is ordered, and a label can make its members [forum moderators](../modules/forum.md). Labels also feed the [contribution module](../modules/contribution.md): a member's minimum is the lowest among their labels, and an "exempt" label means always on track ([decision 0004](../../reference/decisions/0004-contribution.md)).