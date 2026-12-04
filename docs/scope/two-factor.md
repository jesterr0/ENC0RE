# Scope: two-factor login

Status: **built** 2026-12-04 (owner took all five recommendations). Differences from this note: the setting has its own **Settings → Sign-in** card rather than sitting in Settings → Group (it is still saved through `PATCH /api/group` and logged as `settings.group`); wrong codes count on the failed-login limit per account (`user:<id>`) as well as per address; a wrong password in the Account two-factor forms counts on the per-address limit; turning two-factor off is refused (409) while the group requires it of the member; **New recovery codes** takes an authenticator code, not a recovery code; the manager reset answers 409 when two-factor is already off; expired challenges are deleted whenever a new one is made (the worker has no housekeeping job); the authenticator entry is named after the site name, else the group name.

## Problem

An Enc0re account is a username and a password. A manager's account can change every rule, issue invites and reset links, revoke tokens and remove forum posts; a leaked or reused manager password hands all of that over. The failed-login limit (`web/security.py`) slows guessing but does nothing against a password that is already known. Managers need a second factor, and members who want one should be able to turn it on.

Two-factor login protects the browser login. It does not change API tokens, source tokens, invites or the identity-layer extension point.

## Proposal

**The factor: TOTP (RFC 6238).** Six digits, 30-second steps, SHA-1, the format every authenticator app reads (`otpauth://totp/...`). One step either side is accepted for clock drift. A code is used once: the last accepted step is stored per member, and a code at or before it is refused, so a code seen over a shoulder can't be replayed in the same minute.

**Turning it on (Account → Two-factor login).**
1. **Set up** asks for the member's password, then shows a QR code, the key as text (for manual entry) and a code field. The new key is kept as pending; nothing changes yet.
2. The member enters a code from the app. If it matches, two-factor is on, the member's other sessions end (the current one stays), and the page shows **10 recovery codes** once, with Copy and Download. Each code is 10 characters from an unambiguous alphabet, stored as a SHA-256 hash, and works once.
3. While it is on, the section shows when it was turned on, how many recovery codes are left, **New recovery codes** (password + a current code; the old ones stop working) and **Turn off** (password + a current code or a recovery code).

**Logging in.**
1. `POST /api/auth/login` checks the password as today. With two-factor off, nothing changes.
2. With two-factor on, it answers `200 {two_factor: true, challenge: "<token>"}` and sets no session cookie. The challenge is random, stored as a hash in a new `login_challenge` table, lasts 5 minutes and allows 5 code attempts.
3. The login page then asks for the code (with a **Use a recovery code** link). `POST /api/auth/login/two-factor {challenge, code}` checks it and creates the session exactly as the password login does today.
4. A wrong code counts as a failed login on the existing per-address limiter, so guessing codes costs the same as guessing passwords.

**Reset links don't skip it.** A password reset link sets the new password, then, if the member has two-factor on, answers with a challenge instead of a session. A manager who wants the member back in without their device also resets their two-factor (below).

**Lost device.**
- **A recovery code** logs in once and is used up. With fewer than 3 left, the Account page says so.
- **A manager** can reset a member's two-factor from Members (**Reset two-factor**, with a confirmation). It turns two-factor off for that member, deletes their recovery codes and ends their sessions. Logged as `member.two_factor_reset` in the activity log.
- **The last manager** (nobody left to reset them): `enc0re reset-two-factor <username>` on the server, like `create-manager`.

**Requiring it (decision 1).** A group setting in Settings → Group, **Require two-factor login**: Off / Managers / Everyone. A member who must have it but doesn't is let in after the password, but every API call except the session, logout and the two-factor setup routes answers `403 two_factor_setup_required`, and the frontend sends them to Account → Two-factor login with a short explanation. The setting change is logged through `activity.watch_settings`. A manager can't set it to a level that their own account doesn't meet yet (the save says "Turn on two-factor for your own account first").

**Members list (managers).** A **2FA** column: on / off / required but off.

**Session payload.** `/api/session` gains `two_factor_enabled` and `two_factor_setup_required` so the nav and Account page can react.

**Storage.** Migration `0014`:
- `app_user`: `totp_secret` (text, null when off), `totp_pending_secret` (text, null), `totp_enabled_at` (timestamp, null), `totp_last_step` (bigint, null).
- `recovery_code`: id, user_id → `app_user` ON DELETE CASCADE, code_hash, used_at.
- `login_challenge`: id, token_hash (unique), user_id → `app_user` ON DELETE CASCADE, expires_at, attempts. Expired rows are deleted on each login attempt (the worker has no housekeeping job to add it to).
- Setting `auth.require_two_factor`: `off` / `managers` / `everyone`, default `off` (decision 2).

**Code.** `enc0re/auth/totp.py` (secret, `otpauth` URI, `verify(secret, code, last_step)` returning the matched step, recovery code generate/hash/consume), routes in `web/routes/auth.py` (login step) and a small `web/routes/two_factor.py` (`GET/POST/DELETE /api/account/two-factor`, `POST /api/account/two-factor/confirm`, `POST /api/account/two-factor/recovery-codes`, `POST /api/members/{id}/two-factor/reset`). TOTP is about 20 lines of standard library (`hmac`, `struct`, `base64`), checked against the RFC 6238 test vectors, so no TOTP package (decision 3). The QR code is an SVG made on the server with `segno` (pure Python, BSD, no other dependencies) and shown as an image, so the key never goes to a third-party service.

**Activity log.** `member.two_factor_reset` (manager resets someone's), and the setting through `watch_settings`. A member turning their own two-factor on or off gets no entry (their own action, as for API tokens).

## Decisions (owner)

1. **Required or optional.** Recommended: the three-way setting (Off / Managers / Everyone). The gap said "for managers, optional for members"; a setting gives that with one choice and lets a group require it of everyone later at no extra cost. The alternative is always required for managers with no setting, which forces it on every install the moment it is upgraded.
2. **Default.** Recommended: **Off**, so an upgrade never sends existing managers to a setup screen unannounced; the release notes and the Settings page say to turn on "Managers" after each manager has set it up. The alternative is "Managers" by default.
3. **Storing the key.** Recommended: the TOTP key in plain text in the database, as most self-hosted apps do. A database dump would then let someone make codes, but they would still need the password, which is an Argon2 hash. Encrypting it needs a new server secret (`ENC0RE_SECRET_KEY`) that every install must set and back up separately; losing it locks every two-factor account out. Revisit if Enc0re ever gets a server secret for another reason.
4. **Recovery codes.** Recommended: 10 single-use codes, as above. The alternative is none, with only the manager reset; that leaves a lone manager needing shell access for a lost phone.
5. **Remember this device.** Recommended: **no** (out of scope). The session already lasts 30 days and is extended while in use, so a member enters a code about once a month per browser.

## Out of scope

- WebAuthn / passkeys and hardware keys. A later step if wanted; the login challenge flow here is the place it would plug in.
- SMS or email codes (the core sends no messages).
- "Remember this device" (decision 5).
- A list of sessions with revoke.
- Two-factor on the read API or source tokens: those are bearer tokens created from a logged-in session, already revocable.
- Self-service password change (the core has only manager-issued reset links today; unchanged).

## Tests

- **TOTP:** RFC 6238 vectors; ±1 step accepted, ±2 refused; a code reused in the same step refused; a non-digit or wrong-length code refused without error.
- **Enrolment:** wrong password refused; confirming with a wrong code leaves it off; confirming turns it on, ends other sessions, keeps the current one and returns 10 codes; setup while already on is refused.
- **Login:** two-factor off logs in as today; on gives a challenge and no cookie; the right code gives a session; a wrong code counts on the limiter; 5 wrong codes kill the challenge; an expired challenge is refused; a challenge for a deactivated member is refused; a recovery code works once.
- **Reset link:** with two-factor on, a reset answers with a challenge, not a session.
- **Turn off / new codes:** need password and a code; old recovery codes stop working after new ones.
- **Manager reset:** turns it off, deletes codes, ends sessions, writes `member.two_factor_reset`; members get 403; anonymous 401.
- **Requirement:** with "Managers", a manager without it gets `two_factor_setup_required` on any other route but can reach session, logout and setup; members are unaffected; with "Everyone", members too; a manager can't save a level their own account doesn't meet.
- **CLI:** `reset-two-factor` turns it off and ends sessions; unknown user exits 1.
- **Coverage:** the new manager route is in `activity.ACTIONS` (the existing coverage test enforces it).

## Estimate

About 1 day: half a day backend and tests (TOTP, challenge, routes, requirement check, CLI), half a day frontend (Account section with QR and recovery codes, login code step, Members column and reset, the setting).
