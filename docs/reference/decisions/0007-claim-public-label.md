# 0007: A public label on claims

Status: **accepted**. Built 2026-12-25.

## Decision

1. **Free text, for people.** `claim.public_label` holds up to 40 characters on one line, one per claim, or nothing. Its main use is telling members a claim is a repack ("REPACK2"), which decision 0003 otherwise leaves invisible. Private notes (decision 0005) can't do this: only their owner sees them.
2. **Never matched.** Matching, the claim's key and the existing-release rule don't read it. A plain release still completes a claim labelled "REPACK", if it was published after the claim. A claim's label doesn't make a second claim on the same variant possible.
3. **Who edits it.** The owner, and staff on anyone's claim, since it is text everyone reads. A staff change to someone else's label goes in the activity log and to the owner's Inbox. It is left out of the claim's history, so a removed label doesn't stay readable there.
4. **Where it shows.** The claim form (one field per row), My claims, claim history and the title page.
5. **For the group's own tools.** Read API 1.4 gives it on the member's claims, on a title's active claims and in the release check, and `POST /claims` takes it. Completion consumer contract 2.1 has it in every event's `claim`.

## Not done

- An event when a label changes, or changing it through the read API: consumers see it with the claim's next event.
