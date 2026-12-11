"""Member avatars: a small image (animated GIF allowed) shown next to usernames.

Files are named by their content (`avatar-<hash>.<ext>`) in the media dir, like
branding images, so they can be cached forever. Two members may upload the same
file, so a file is deleted only when no member uses it any more. SVG and ICO
are refused: an avatar is a picture, and SVG would need the extra checks that
branding images get.
"""

from __future__ import annotations

import hashlib
import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from enc0re.auth.access import lock_member_access
from enc0re.branding import ImageRejected, media_dir, sniff
from enc0re.models import User

log = logging.getLogger(__name__)

MAX_AVATAR_BYTES = 2 * 1024 * 1024
KINDS = {"png", "jpg", "webp", "gif"}


class AvatarRejected(ValueError):
    pass


def avatar_url(user: User) -> str | None:
    return f"/media/{user.avatar}" if user.avatar else None


def store_avatar(user: User, data: bytes) -> str | None:
    if not data:
        raise AvatarRejected("The upload is empty.")
    if len(data) > MAX_AVATAR_BYTES:
        raise AvatarRejected(f"An avatar must be at most {MAX_AVATAR_BYTES // 1024 // 1024} MB.")
    try:
        ext = sniff(data, allow_svg=False)
    except ImageRejected:
        ext = None
    if ext not in KINDS:
        raise AvatarRejected("Use a PNG, JPEG, WebP, or GIF image.")
    name = f"avatar-{hashlib.sha256(data).hexdigest()[:16]}.{ext}"
    target = media_dir() / name
    if not target.exists():
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
    return replace_avatar(user, name)


def replace_avatar(user: User, name: str | None) -> str | None:
    """Change the reference under the member lock and return the old file to check."""
    previous = user.avatar
    user.avatar = name
    return previous if previous != name else None


def reclaim_avatar(db: Session, name: str | None) -> None:
    """Check the committed references under the same lock used by uploads."""
    if name is None:
        return
    lock_member_access(db)
    in_use = db.scalar(select(User.id).where(User.avatar == name).limit(1))
    if in_use is None:
        try:
            (media_dir() / name).unlink(missing_ok=True)
        except OSError:
            log.exception("Could not reclaim unused avatar %s", name)
