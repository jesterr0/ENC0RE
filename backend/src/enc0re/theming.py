"""Themes, site CSS, personal CSS, and the files that CSS may use.

The cascade, lowest to highest: app.css → site CSS → the visitor's theme (its
palette, then its CSS) → the member's personal CSS. The built-in theme
"Default" (id None) is the app.css palette plus `branding.palette`, so palettes
stored before themes existed keep working.

Each layer is served as a stylesheet at /media/css/<kind>-<key>-<hash>.css,
built from the database on request. The hash is of the current text, so a URL
can be cached forever and a stale one stops resolving. Nothing is written to
disk, so a lost media volume loses no CSS.
"""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enc0re.branding import ImageRejected, media_dir, sniff
from enc0re.css import palette_css
from enc0re.models import Theme, User
from enc0re.settings import get_setting, set_setting

Seasonal = Literal["off", "snow", "auto"]
DateFormat = Literal["ymd", "dmy", "mdy"]

DEFAULT_THEME_NAME = "Default"
STYLESHEET = re.compile(r"^(site|theme|user)-(default|\d{1,18})-([0-9a-f]{16})\.css$")
MAX_ASSET_BYTES = 1024 * 1024
MAX_ASSETS = 50


class AssetRejected(ValueError):
    pass


# ---------------------------------------------------------------- stylesheets


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _url(kind: str, key: str | int, text: str) -> str | None:
    return f"/media/css/{kind}-{key}-{_digest(text)}.css" if text else None


def site_text(db: Session) -> str:
    return get_setting(db, "branding.site_css") or ""


def theme_text(db: Session, theme: Theme | None) -> str:
    """The built-in theme when `theme` is None."""
    if theme is None:
        return palette_css(get_setting(db, "branding.palette"))
    return "\n".join(part for part in (palette_css(theme.palette), theme.css) if part)


def personal_enabled(db: Session) -> bool:
    return bool(get_setting(db, "branding.personal_css"))


def user_text(db: Session, user: User) -> str:
    return (user.custom_css or "") if personal_enabled(db) else ""


def themes(db: Session) -> list[Theme]:
    return list(db.scalars(select(Theme).order_by(func.lower(Theme.name))))


def theme_list(db: Session) -> list[dict]:
    """Public: every theme a visitor can pick, the built-in one first."""
    out = [
        {
            "id": None,
            "name": DEFAULT_THEME_NAME,
            "css_url": _url("theme", "default", theme_text(db, None)),
        }
    ]
    out += [
        {"id": t.id, "name": t.name, "css_url": _url("theme", t.id, theme_text(db, t))}
        for t in themes(db)
    ]
    return out


def default_theme_id(db: Session) -> int | None:
    """The stored default, or None if it was never set or its theme is gone."""
    value = get_setting(db, "branding.default_theme")
    return value if value is not None and db.get(Theme, value) is not None else None


def public_view(db: Session) -> dict:
    return {
        "themes": theme_list(db),
        "default_theme_id": default_theme_id(db),
        "site_css_url": _url("site", "default", site_text(db)),
        "personal_css": personal_enabled(db),
        "seasonal": get_setting(db, "branding.seasonal"),
    }


BUILTIN_THEME = 0
"""The appearance API's theme_id for "the built-in theme, whatever the site default"."""


def appearance(db: Session, user: User) -> dict:
    """theme_id: None follows the site default, BUILTIN_THEME is the built-in theme."""
    return {
        "theme_id": BUILTIN_THEME if user.builtin_theme else user.theme_id,
        "color_scheme": user.color_scheme,
        "css_url": _url("user", user.id, user_text(db, user)),
        "seasonal_effects": user.seasonal_effects,
        "time_zone": user.time_zone,
        "date_format": user.date_format,
    }


def stylesheet(db: Session, name: str) -> str | None:
    """The text behind a /media/css/ name, or None when it is unknown or out of date."""
    m = STYLESHEET.match(name)
    if not m:
        return None
    kind, key, digest = m.groups()
    if kind == "site" and key == "default":
        text = site_text(db)
    elif kind == "theme":
        theme = None if key == "default" else db.get(Theme, int(key))
        if key != "default" and theme is None:
            return None
        text = theme_text(db, theme)
    elif kind == "user" and key != "default":
        user = db.get(User, int(key))
        text = user_text(db, user) if user is not None and user.is_active else ""
    else:
        return None
    return text if text and _digest(text) == digest else None


# ---------------------------------------------------------------- assets


def sniff_asset(data: bytes) -> str:
    if data[:4] == b"wOF2":
        return "woff2"
    if data[:4] == b"wOFF":
        return "woff"
    try:
        return sniff(data)
    except ImageRejected as exc:
        if str(exc).startswith("Use a "):  # not a known type at all
            raise AssetRejected(
                "Use a WOFF2 or WOFF font, or a PNG, JPEG, WebP, GIF, ICO, or SVG image."
            ) from None
        raise AssetRejected(str(exc)) from None  # an SVG that failed its checks


def store_asset(db: Session, data: bytes, label: str, actor_id: int | None) -> dict:
    if not data:
        raise AssetRejected("The upload is empty.")
    if len(data) > MAX_ASSET_BYTES:
        raise AssetRejected(f"A file must be at most {MAX_ASSET_BYTES // 1024} KB.")
    ext = sniff_asset(data)
    name = f"asset-{hashlib.sha256(data).hexdigest()[:16]}.{ext}"
    assets = [a for a in get_setting(db, "branding.assets") if a["file"] != name]
    if len(assets) >= MAX_ASSETS:
        raise AssetRejected(f"At most {MAX_ASSETS} files; delete one first.")
    target = media_dir() / name
    if not target.exists():
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
    entry = {"file": name, "label": label.strip()[:100] or name, "bytes": len(data)}
    set_setting(db, "branding.assets", [*assets, entry], actor_id=actor_id)
    return entry


def remove_asset(db: Session, name: str, actor_id: int | None) -> bool:
    assets = get_setting(db, "branding.assets")
    kept = [a for a in assets if a["file"] != name]
    if len(kept) == len(assets):
        return False
    set_setting(db, "branding.assets", kept, actor_id=actor_id)
    (media_dir() / name).unlink(missing_ok=True)
    return True


def asset_list(db: Session) -> list[dict]:
    return [{**a, "url": f"/media/{a['file']}"} for a in get_setting(db, "branding.assets")]
