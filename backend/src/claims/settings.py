"""Instance settings with defaults.

Every key the application reads must be listed in DEFAULTS. Stored values
override defaults; a missing row means "use the default".
"""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from claims.models import InstanceSetting

DEFAULTS: dict[str, Any] = {
    "group.name": "",
    # Claimable scopes. Variants live in versioned profiles (claims.variants).
    "claims.scopes": ["movie", "season"],
    # Active claims per member; None means no limit (the default, owner 2026-12-02).
    "claims.active_limit": None,
    # When a release of the variant already exists: "warn" (confirm to claim) or "block".
    "claims.existing_release_rule": "warn",
    # Days a claim lives without renewal; None means claims never expire.
    "claims.lifetime_days": None,
    # Show the expiry notice this many days before a claim expires.
    "claims.reminder_days": 3,
    # Hours between catalog copies from TMDB-Service (the worker; managers can also
    # ask for one from Browse). A full copy takes about 20 s.
    "catalog.refresh_interval_hours": 6,
    # Release group tags whose releases complete claims (case-insensitive).
    # Empty: every sighting goes to review.
    "matching.group_tags": [],
    # Hours around a claim's creation in which a sighting goes to review
    # instead of completing it (clock and timezone error). 0 by default: sources
    # send timestamps with an offset (docs/contracts/release-source.md), so a
    # release published after the claim completes it (owner 2026-12-02).
    "matching.tolerance_hours": 0,
    # Branding (claims.branding). site_name None falls back to group.name.
    "branding.site_name": None,
    "branding.palette": None,
    "branding.logo": None,
    "branding.favicon": None,
    "branding.default_scheme": None,  # None means claims.branding.DEFAULT_SCHEME
    # Theming (claims.theming). default_theme None is the built-in "Default" theme.
    "branding.default_theme": None,
    "branding.site_css": "",
    # Whether members may add personal CSS (only they see it).
    "branding.personal_css": True,
    # Uploaded files CSS may use: [{"file": "asset-<hash>.woff2", "label": str, "bytes": int}].
    "branding.assets": [],
}


def get_setting(db: Session, key: str) -> Any:
    if key not in DEFAULTS:
        raise KeyError(f"unknown setting {key!r}")
    # A stored JSON null is a real value (e.g. "no claim limit"), so test the row.
    row = db.execute(select(InstanceSetting.value).where(InstanceSetting.key == key)).first()
    return DEFAULTS[key] if row is None else row.value


def set_setting(db: Session, key: str, value: Any, actor_id: int | None = None) -> None:
    if key not in DEFAULTS:
        raise KeyError(f"unknown setting {key!r}")
    stmt = insert(InstanceSetting).values(key=key, value=value, updated_by_id=actor_id)
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=[InstanceSetting.key],
            set_={
                "value": stmt.excluded.value,
                "updated_by_id": actor_id,
                "updated_at": func.now(),
            },
        )
    )


SCOPES = ("movie", "season")
MEDIA_TYPE_SCOPE = {"movie": "movie", "tv": "season"}


def enabled_scopes(db: Session) -> list[str]:
    return [s for s in get_setting(db, "claims.scopes") if s in SCOPES]
