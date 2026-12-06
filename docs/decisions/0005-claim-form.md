# 0005: Claim form, attribute spellings, editing and deleting claims

Status: **accepted** (owner chose the direction 2026-12-06: aliases rather than regex, one note per submit, the table form everywhere, owners and managers edit and delete). Built 2026-12-06.

## Decision

1. **Spellings, not regex.** Every value of the variant profile, attribute or qualifier, has a label and up to 16 aliases (`ValueDef.aliases`). The default parser finds a value by its label or an alias as whole words, ignoring case, apostrophes and punctuation (`alias_words`: "Dolby.Vision" = "dolby vision"), longest spelling first. One spelling names one value in its attribute. Managers don't write regular expressions: a bad pattern can match too much, stall matching (catastrophic backtracking), and is hard to read back.
2. **Built-in patterns stay for the attributes they know.** `res`, `dr`, `source` and `cut` keep the parser's patterns, which handle what a spelling can't ("4K Remastered 1080p" is 1080p; "HDR" is not "HDR10+"). A profile attribute's labels and aliases count when those patterns find no value the profile has, so "SDR" or a new attribute ("Audio: Atmos, DTS:X") works without code. Qualifiers use only the profile's spellings (decision 0003). Parser version 3.
3. **Try a name.** Settings → Release variants has "Try a release name": `POST /api/variant-profile/try` (managers) reads a name against the profile being edited, before it is applied, and reports the values found, the variant(s) it fits and the group tag.
4. **The claim form is a table** (`ClaimTable`): one row per claim, one column per attribute and qualifier, in the profile's order. An attribute offers only the values some enabled variant has with the values to its left; a single possible value shows fixed. Each row shows the server's check (`GET /api/claims/check`). One submit claims every row. The title page, Browse, Suggestions and "Claim another season" all use it.
5. **Private notes.** `claim.notes` (text, up to 1,000 characters). One note per submit, stored on every claim made by it. Only the owner reads or writes them; every API answer to anyone else, managers included, has `notes: null`. The read API doesn't carry them.
6. **Editing.** `PATCH /api/claims/{id}` changes the season, the variant (with its qualifiers) and the notes; fields left out keep theirs. The owner edits their own claim; a manager anyone's season and variant, never the notes. Season and variant change only on an active claim, and the new unit of work passes the same rules as a new claim (taken, blocked title, existing release, unlisted season, variant in the profile) except the active-claim limit, since it is the same claim. The claim's history gets an `edited` event ("Season 2 · 1080p → Season 1 · 2160p"); a manager's edit of someone else's claim goes in the activity log. Consumers are not told of edits (no event type for it yet).
7. **Deleting.** `DELETE /api/claims/{id}` removes the claim and its history. The owner deletes their own unless it is completed (a completed claim is the record of a release and carries contribution points); a manager deletes any claim, and a completed one takes its contribution entry with it. An active claim's deletion reaches consumers as `claim.canceled` with reason "Claim deleted.". A manager's deletion of someone else's claim goes in the activity log. Release (cancel) stays for ending a claim while keeping its record.

## Not done

- Re-Release (Repack, Proper) as a column: decision 0003 still holds, a repack completes the original claim by chronology.
- Free-text cuts: a cut is a qualifier value from the manager's list, so releases can be matched against it.
- A `claim.edited` event for consumers.
