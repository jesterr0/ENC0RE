"""Member avatars: a small image (animated GIF allowed) shown next to usernames.

Files are named by their content (`avatar-<hash>.<ext>`) in the media dir, like
branding images, so they can be cached forever. Two members may upload the same
file, so a file is deleted only when no member uses it any more. SVG and ICO
are refused: an avatar is a picture, and SVG would need the extra checks that
branding images get.
"""

from __future__ import annotations

import hashlib

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enc0re.branding import ImageRejected, media_dir, sniff
from enc0re.models import User

MAX_AVATAR_BYTES = 2 * 1024 * 1024
KINDS = {"png", "jpg", "webp", "gif"}


class AvatarRejected(ValueError):
    pass


def avatar_url(user: User) -> str | None:
    return f"/media/{user.avatar}" if user.avatar else None


def store_avatar(db: Session, user: User, data: bytes) -> str:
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
    _replace(db, user, name)
    return name


def remove_avatar(db: Session, user: User) -> None:
    _replace(db, user, None)


def _replace(db: Session, user: User, name: str | None) -> None:
    previous = user.avatar
    user.avatar = name
    db.flush()
    if previous and previous != name:
        in_use = db.scalar(select(func.count()).select_from(User).where(User.avatar == previous))
        if not in_use:
            (media_dir() / previous).unlink(missing_ok=True)
