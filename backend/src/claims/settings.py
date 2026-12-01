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
    "catalog.refresh_interval_hours": 24,
}


def get_setting(db: Session, key: str) -> Any:
    if key not in DEFAULTS:
        raise KeyError(f"unknown setting {key!r}")
    value = db.scalar(select(InstanceSetting.value).where(InstanceSetting.key == key))
    return DEFAULTS[key] if value is None else value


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
