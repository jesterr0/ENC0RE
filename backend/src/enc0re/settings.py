"""Instance settings with defaults.

Every key the application reads must be listed in DEFAULTS. Stored values
override defaults; a missing row means "use the default".
"""

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from enc0re.models import InstanceSetting

DEFAULTS: dict[str, Any] = {
    "group.name": "",
    # Claimable scopes. Variants live in versioned profiles (enc0re.variants).
    "claims.scopes": ["movie", "season"],
    "claims.manual_completion_role": "manager",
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
    # A release name with no group tag: "review" (it may be the group's, mistyped)
    # or "ignore" (the group always tags its releases).
    "matching.untagged": "review",
    # Hours around a claim's creation in which a sighting goes to review
    # instead of completing it (clock and timezone error). 0 by default: sources
    # send timestamps with an offset (docs/reference/contracts/release-source.md), so a
    # release published after the claim completes it (owner 2026-12-02).
    "matching.tolerance_hours": 0,
    # Branding (enc0re.branding). site_name None falls back to group.name.
    "branding.site_name": None,
    "branding.palette": None,
    "branding.logo": None,
    "branding.favicon": None,
    "branding.background": None,
    "branding.default_scheme": None,  # None means enc0re.branding.DEFAULT_SCHEME
    # Theming (enc0re.theming). default_theme None is the built-in "Default" theme.
    "branding.default_theme": None,
    "branding.site_css": "",
    # Whether members may add personal CSS (only they see it).
    "branding.personal_css": True,
    # Uploaded files CSS may use: [{"file": "asset-<hash>.woff2", "label": str, "bytes": int}].
    "branding.assets": [],
    # Seasonal effects: "off", "snow", or "auto" (snow from December 1 to January 1,
    # by each visitor's own date). Members can turn them off on Account.
    "branding.seasonal": "off",
    # Contribution module (enc0re.contribution, decision 0004). Off by default.
    "contribution.enabled": False,
    # Points count toward a member's standing for this many days, then fall off.
    "contribution.window_days": 42,
    # First matching rule wins; the last one matches everything (enc0re.contribution.Rules).
    "contribution.rules": [
        {"label": "Default", "match": {}, "movie": 1.0, "episode": 0.5},
    ],
    # Round a season's points up to a whole point.
    "contribution.round_up_seasons": False,
    # Active points every member should hold; None: no minimum, everyone is on track.
    "contribution.minimum": None,
    # Members who joined this many days ago or less show as "new", not at risk or below.
    "contribution.grace_days": 42,
    # "At risk": on track today, below once the points falling off within this many days go.
    "contribution.warning_days": 14,
    # Tools module (enc0re.tools, docs/scope/tools.md). Off by default.
    "tools.enabled": False,
    # Members tick "I'm up to date" per tool; off hides the ticks and counts.
    "tools.acknowledgments": True,
    # Forum module (enc0re.forum, docs/scope/forum.md). Off by default.
    "forum.enabled": False,
    # Tracker requests (docs/scope/request-sources.md): the strip of the top open requests
    # above Browse.
    "requests.strip": True,
    # Header links hidden from members (managers see them all). Keys from
    # NAV_ITEMS; Browse and My claims always show. A hidden page still opens by URL.
    "nav.hidden": [],
    # Who must use two-factor login (docs/scope/two-factor.md): "off", "managers", "everyone".
    "auth.require_two_factor": "off",
    # Weekly points report for staff (operator event ops.points_report): None is off,
    # else {"weekday": 0-6 (Monday is 0), "hour": 0-23} in UTC. The time of the last one.
    "ops.points_report": None,
    "ops.points_report_last": None,
    # Log entries kept in the database (enc0re.logs): whichever limit is reached first.
    "logs.retention_days": 14,
    "logs.max_rows": 50000,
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


# Header links a manager can hide from members ("nav.hidden").
NAV_ITEMS = (
    "suggestions",
    "requests",
    "history",
    "contribution",
    "releases",
    "stats",
    "forum",
    "lists",
    "tools",
    "docs",
)


def nav_hidden(db: Session) -> list[str]:
    return [k for k in get_setting(db, "nav.hidden") if k in NAV_ITEMS]


SCOPES = ("movie", "season")
MEDIA_TYPE_SCOPE = {"movie": "movie", "tv": "season"}


def enabled_scopes(db: Session) -> list[str]:
    return [s for s in get_setting(db, "claims.scopes") if s in SCOPES]
