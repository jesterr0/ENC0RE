# 0006: Custom qualifier values (cuts a member types in)

Status: **accepted** (owner chose this over manual-only completion and manager approval, 2026-12-06). Builds on decision 0003.

## Decision

1. **Who and where.** Any member can add a value to a qualifier from the claim form. The Cut (or Extra) cell is a combo box: typing filters the listed values, and text that matches none offers `Add "Redux"`. `POST /api/qualifiers/{key}/values` stores it (the API also takes optional `aliases`, the form does not send them: the name alone matches as whole words); the claim then uses it like a listed value (`cut=redux|res=1080p`).
2. **Matching is unchanged.** The label and the aliases are matched in release names as whole words, ignoring case, apostrophes and punctuation, exactly like a manager's values (decision 0003, rule 2). An adapter can also send the value's key as `cut` evidence. A custom value never completes a plain claim, and a plain release never completes a custom one.
3. **Storage.** Custom values live in `custom_qualifier_value`, outside the stored profile versions. The loaded profile (`current_profile`) merges them into their qualifier; `Profile.custom` says which values they are. `GET /api/group` returns the manager's `definition` without them and lists them under `custom_values`, so saving the profile in Settings never turns them into listed values. Applying a profile merges them in again, so their claims are never re-keyed to review.
4. **Shared, not duplicated.** A name that is already a spelling of a value (listed or custom) returns that value. The key is a slug of the label; a different name with the same slug, or an alias that belongs to another value, is refused (409). At most 100 custom values per qualifier.
5. **A manager takes over by listing it.** If a profile later has a value with the same key or a clashing spelling, the custom value is skipped; claims that used a skipped key show up in the existing profile review (`not_in_profile`) for the manager to re-key.
6. **No qualifier, no custom values.** A group whose profile has no Cut qualifier has no Cut cell to type in; the manager's choice not to use cuts stands.

## Not done

Removing or renaming a custom value; showing managers the custom list in Settings; promoting one to a listed value in one click (list it with the same key instead); per-member limits beyond the cap.
