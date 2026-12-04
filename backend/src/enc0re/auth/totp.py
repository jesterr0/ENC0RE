"""Two-factor login: TOTP codes (RFC 6238), recovery codes and login challenges.

The authenticator key is stored as base32 text (owner decision 3 in
docs/scope/two-factor.md): a database dump still needs the Argon2-hashed
password to be any use. Recovery codes and challenge tokens are stored as
SHA-256 hashes, like sessions and API tokens.
"""

import base64
import hashlib
import hmac
import io
import secrets
import struct
import time
from datetime import UTC, datetime, timedelta
from urllib.parse import quote, urlencode

import segno
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from enc0re.models import LoginChallenge, RecoveryCode, User
from enc0re.settings import get_setting

STEP_SECONDS = 30
DIGITS = 6
# Steps either side of now that are accepted (clock drift).
DRIFT_STEPS = 1

RECOVERY_CODES = 10
# No 0/o, 1/l/i: easy to read off a printout.
RECOVERY_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyz"
RECOVERY_LENGTH = 10
# The Account page warns below this many unused codes.
RECOVERY_LOW = 3

CHALLENGE_MINUTES = 5
CHALLENGE_ATTEMPTS = 5

REQUIRE_LEVELS = ("off", "managers", "everyone")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


# ---------------------------------------------------------------- TOTP


def new_secret() -> str:
    """A fresh 160-bit key, base32 without padding (32 characters)."""
    return base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")


def _key(secret: str) -> bytes:
    return base64.b32decode(secret + "=" * (-len(secret) % 8))


def current_step(now: float | None = None) -> int:
    return int((time.time() if now is None else now) // STEP_SECONDS)


def code_at(secret: str, step: int) -> str:
    """The code for one 30-second step (RFC 4226 HOTP with the step as counter)."""
    digest = hmac.new(_key(secret), struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10**DIGITS).zfill(DIGITS)


def matching_step(
    secret: str, code: str, last_step: int | None, now: float | None = None
) -> int | None:
    """The step `code` is valid for, within the drift, and later than `last_step`
    (a code is used once). None when it doesn't match."""
    code = code.strip().replace(" ", "")
    if len(code) != DIGITS or not code.isdigit():
        return None
    step = current_step(now)
    for candidate in range(step - DRIFT_STEPS, step + DRIFT_STEPS + 1):
        if last_step is not None and candidate <= last_step:
            continue
        if hmac.compare_digest(code_at(secret, candidate), code):
            return candidate
    return None


def otpauth_uri(secret: str, account: str, issuer: str) -> str:
    """The link authenticator apps read from the QR code."""
    issuer = issuer or "Enc0re"
    label = quote(f"{issuer}:{account}", safe="")
    params = urlencode(
        {"secret": secret, "issuer": issuer, "digits": DIGITS, "period": STEP_SECONDS}
    )
    return f"otpauth://totp/{label}?{params}"


def qr_svg(uri: str) -> str:
    """The QR code as an SVG document, made here so the key never leaves the server."""
    buffer = io.BytesIO()
    segno.make(uri, error="m").save(buffer, kind="svg", scale=5, border=2, xmldecl=False)
    return buffer.getvalue().decode()


def is_code(value: str) -> bool:
    """A six-digit code (otherwise the value is treated as a recovery code)."""
    value = value.strip().replace(" ", "")
    return len(value) == DIGITS and value.isdigit()


def check_code(db: Session, user: User, code: str) -> bool:
    """Check an authenticator code for `user` and mark its step used."""
    if user.totp_secret is None:
        return False
    # Lock the row so two requests can't both accept the same code.
    db.execute(select(User.id).where(User.id == user.id).with_for_update())
    db.refresh(user, ["totp_last_step"])
    step = matching_step(user.totp_secret, code, user.totp_last_step)
    if step is None:
        return False
    user.totp_last_step = step
    return True


def check_second_factor(db: Session, user: User, value: str) -> bool:
    """An authenticator code or an unused recovery code (which is then used up)."""
    if is_code(value):
        return check_code(db, user, value)
    return use_recovery_code(db, user, value)


# ---------------------------------------------------------------- recovery codes


def _normalize(code: str) -> str:
    return "".join(c for c in code.lower() if c.isalnum())


def new_recovery_codes(db: Session, user: User) -> list[str]:
    """Replace the member's recovery codes with RECOVERY_CODES new ones, shown once."""
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    codes = []
    for _ in range(RECOVERY_CODES):
        raw = "".join(secrets.choice(RECOVERY_ALPHABET) for _ in range(RECOVERY_LENGTH))
        codes.append(f"{raw[:5]}-{raw[5:]}")
        db.add(RecoveryCode(user_id=user.id, code_hash=_hash(raw)))
    db.flush()
    return codes


def use_recovery_code(db: Session, user: User, code: str) -> bool:
    raw = _normalize(code)
    if len(raw) != RECOVERY_LENGTH:
        return False
    result = db.execute(
        update(RecoveryCode)
        .where(
            RecoveryCode.user_id == user.id,
            RecoveryCode.code_hash == _hash(raw),
            RecoveryCode.used_at.is_(None),
        )
        .values(used_at=func.now())
    )
    return result.rowcount > 0


def recovery_codes_left(db: Session, user_id: int) -> int:
    return db.scalar(
        select(func.count()).where(RecoveryCode.user_id == user_id, RecoveryCode.used_at.is_(None))
    )


# ---------------------------------------------------------------- on, off, required


def turn_on(db: Session, user: User, step: int) -> list[str]:
    """Make the pending key live; returns the new recovery codes."""
    user.totp_secret = user.totp_pending_secret
    user.totp_pending_secret = None
    user.totp_enabled_at = datetime.now(UTC)
    user.totp_last_step = step
    return new_recovery_codes(db, user)


def turn_off(db: Session, user: User) -> None:
    user.totp_secret = None
    user.totp_pending_secret = None
    user.totp_enabled_at = None
    user.totp_last_step = None
    db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    db.execute(delete(LoginChallenge).where(LoginChallenge.user_id == user.id))


def required_level(db: Session) -> str:
    return get_setting(db, "auth.require_two_factor")


def required_for(user: User, level: str) -> bool:
    return level == "everyone" or (level == "managers" and user.is_manager)


def setup_required(db: Session, user: User) -> bool:
    """The group requires two-factor of this member and it isn't on yet."""
    return not user.two_factor_enabled and required_for(user, required_level(db))


# ---------------------------------------------------------------- login challenges


def create_challenge(db: Session, user: User) -> str:
    """Start the code step of a login. Returns the token the client sends back."""
    db.execute(delete(LoginChallenge).where(LoginChallenge.expires_at <= func.now()))
    token = secrets.token_urlsafe(32)
    db.add(
        LoginChallenge(
            token_hash=_hash(token),
            user_id=user.id,
            expires_at=datetime.now(UTC) + timedelta(minutes=CHALLENGE_MINUTES),
        )
    )
    db.flush()
    return token


def find_challenge(db: Session, token: str) -> LoginChallenge | None:
    """The live challenge for a token, locked for this transaction, or None."""
    row = db.scalar(
        select(LoginChallenge).where(LoginChallenge.token_hash == _hash(token)).with_for_update()
    )
    if row is None:
        return None
    if (
        row.expires_at <= datetime.now(UTC)
        or row.attempts >= CHALLENGE_ATTEMPTS
        or not row.user.is_active
        or not row.user.two_factor_enabled
    ):
        db.delete(row)
        db.flush()
        return None
    return row
