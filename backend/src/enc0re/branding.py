"""Branding: site name, colour palette, logo, favicon, and sign-in background.

Managers set these in the UI. They are instance settings (enc0re.settings) so
they survive upgrades. Images live in ENC0RE_MEDIA_DIR under content-addressed
names (`logo-<hash>.png`), so they can be cached forever and replaced safely.

Uploaded images are identified by their bytes, never by the name or the
Content-Type the browser sent. SVG is accepted only after rejecting DTDs,
scripts, event handlers, and external references, and /media/ responses carry
`Content-Security-Policy: sandbox` so even a missed vector cannot run script in
the site's origin.

ENC0RE_BRANDING_* environment variables seed values on `enc0re migrate` only
when the setting has never been stored, so a manager's later change wins.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from enc0re.config import get_config
from enc0re.models import InstanceSetting
from enc0re.settings import get_setting, set_setting

log = logging.getLogger("enc0re.branding")

# background: the photo or picture behind the sign-in page and one-time link pages.
ImageKind = Literal["logo", "favicon", "background"]
MAX_BYTES: dict[str, int] = {
    "logo": 512 * 1024,
    "favicon": 128 * 1024,
    "background": 4 * 1024 * 1024,
}
# The design tokens in frontend/src/app.css; each has a light and a dark value.
HEX = r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$"
MEDIA_NAME = re.compile(
    r"^(logo|favicon|background|asset|avatar)-[0-9a-f]{16}\.(png|jpg|webp|gif|ico|svg|woff2|woff)$"
)
CONTENT_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
    "ico": "image/x-icon",
    "svg": "image/svg+xml",
    "woff2": "font/woff2",
    "woff": "font/woff",
}


class ImageRejected(ValueError):
    pass


Token = Literal[
    "bg",
    "surface",
    "raised",
    "row",
    "input",
    "text",
    "muted",
    "subtle",
    "border",
    "accent",
    "accent-text",
    "button",
    "button-text",
    "danger",
]
# Which scheme a browser shows before its user picks one. "system" follows the OS.
Scheme = Literal["dark", "light", "system"]
DEFAULT_SCHEME: Scheme = "dark"
Color = Annotated[str, Field(pattern=HEX)]


class Palette(BaseModel):
    """Partial overrides; tokens left out keep the built-in colours."""

    light: dict[Token, Color] = Field(default_factory=dict)
    dark: dict[Token, Color] = Field(default_factory=dict)


# ---------------------------------------------------------------- images


def media_dir() -> Path:
    path = Path(get_config().media_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def sniff(data: bytes, *, allow_svg: bool = True) -> str:
    """Return the file extension for supported image bytes, or raise ImageRejected."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"\x00\x00\x01\x00":
        return "ico"
    head = data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if (
        allow_svg
        and head.startswith((b"<svg", b"<?xml", b"<!--"))
        and b"<svg" in data[:4096].lower()
    ):
        check_svg(data)
        return "svg"
    raise ImageRejected("Use a PNG, JPEG, WebP, GIF, ICO, or SVG image.")


_DANGEROUS_TAGS = {"script", "foreignobject", "iframe", "object", "embed", "handler"}


def check_svg(data: bytes) -> None:
    lowered = data.lower()
    # DTDs enable entity expansion attacks and external entity loading.
    if b"<!doctype" in lowered or b"<!entity" in lowered:
        raise ImageRejected("SVG files with a DOCTYPE or entities are not allowed.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ImageRejected(f"The SVG is not valid XML: {exc}") from None
    if root.tag.rsplit("}", 1)[-1].lower() != "svg":
        raise ImageRejected("The file's root element is not <svg>.")
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1].lower() if isinstance(el.tag, str) else ""
        if tag in _DANGEROUS_TAGS:
            raise ImageRejected(f"SVG <{tag}> elements are not allowed.")
        for name, value in el.attrib.items():
            local = name.rsplit("}", 1)[-1].lower()
            if local.startswith("on"):
                raise ImageRejected("SVG event handler attributes are not allowed.")
            if local == "href" and not value.strip().startswith("#"):
                raise ImageRejected("SVG links to other resources are not allowed.")
        if tag == "style" and el.text and ("@import" in el.text or "url(" in el.text):
            raise ImageRejected("SVG styles may not load other resources.")


def store_image(db: Session, kind: ImageKind, data: bytes, actor_id: int | None) -> str:
    if not data:
        raise ImageRejected("The upload is empty.")
    if len(data) > MAX_BYTES[kind]:
        raise ImageRejected(f"The {kind} must be at most {MAX_BYTES[kind] // 1024} KB.")
    ext = sniff(data)
    name = f"{kind}-{hashlib.sha256(data).hexdigest()[:16]}.{ext}"
    target = media_dir() / name
    if not target.exists():
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
    previous = get_setting(db, f"branding.{kind}")
    set_setting(db, f"branding.{kind}", name, actor_id=actor_id)
    if previous and previous != name:
        _remove(previous)
    return name


def remove_image(db: Session, kind: ImageKind, actor_id: int | None) -> None:
    previous = get_setting(db, f"branding.{kind}")
    set_setting(db, f"branding.{kind}", None, actor_id=actor_id)
    if previous:
        _remove(previous)


def _remove(name: str) -> None:
    if MEDIA_NAME.match(name):
        (media_dir() / name).unlink(missing_ok=True)


def media_path(name: str) -> Path | None:
    """Resolve a /media/ request to a file, or None. Only generated names are served."""
    if not MEDIA_NAME.match(name):
        return None
    path = media_dir() / name
    return path if path.is_file() else None


# ---------------------------------------------------------------- public view


def branding(db: Session) -> dict:
    from enc0re.theming import public_view  # theming imports this module
    from enc0re.web.docs_site import docs_url

    site_name = get_setting(db, "branding.site_name") or get_setting(db, "group.name") or "Enc0re"
    logo = get_setting(db, "branding.logo")
    favicon = get_setting(db, "branding.favicon")
    background = get_setting(db, "branding.background")
    return {
        "site_name": site_name,
        "logo_url": f"/media/{logo}" if logo else None,
        "favicon_url": f"/media/{favicon}" if favicon else None,
        "background_url": f"/media/{background}" if background else None,
        "palette": get_setting(db, "branding.palette") or {"light": {}, "dark": {}},
        "default_scheme": get_setting(db, "branding.default_scheme") or DEFAULT_SCHEME,
        "docs_url": docs_url(),
        **public_view(db),
    }


# ---------------------------------------------------------------- env seed


def _unset(db: Session, key: str) -> bool:
    return db.scalar(select(InstanceSetting.key).where(InstanceSetting.key == key)) is None


def seed_from_env(db: Session) -> list[str]:
    """Apply ENC0RE_BRANDING_* values for settings that were never stored."""
    cfg = get_config()
    seeded = []
    if cfg.branding_site_name and _unset(db, "branding.site_name"):
        set_setting(db, "branding.site_name", cfg.branding_site_name.strip())
        seeded.append("site_name")
    if cfg.branding_palette and _unset(db, "branding.palette"):
        palette = Palette.model_validate(json.loads(cfg.branding_palette))
        set_setting(db, "branding.palette", palette.model_dump())
        seeded.append("palette")
    for kind, path in (("logo", cfg.branding_logo_file), ("favicon", cfg.branding_favicon_file)):
        if path and _unset(db, f"branding.{kind}"):
            store_image(db, kind, Path(path).read_bytes(), actor_id=None)
            seeded.append(kind)
    if seeded:
        log.info("seeded branding from environment: %s", ", ".join(seeded))
    return seeded


TOKENS = get_args(Token)
