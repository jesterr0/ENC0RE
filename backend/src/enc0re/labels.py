"""Member labels (docs/scope/member-labels.md).

Managers define labels (name, colour, optional icon from a fixed Lucide list)
and assign several per member. They show next to usernames; a label can colour
the name, and a label can be hidden from members. Labels never grant access.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from enc0re.models import MemberLabel, MemberLabelAssignment, User

MAX_LABELS = 32
MAX_PER_MEMBER = 8
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")

# Lucide icon names (https://lucide.dev). The frontend maps the same names to
# components in frontend/src/lib/labelIcons.ts; tests/test_labels.py checks the two agree.
ICONS = (
    "award",
    "badge-check",
    "ban",
    "bookmark",
    "bot",
    "bug",
    "camera",
    "captions",
    "circle-pause",
    "clapperboard",
    "clock",
    "coffee",
    "crown",
    "eye",
    "film",
    "flag",
    "flame",
    "gem",
    "ghost",
    "globe",
    "graduation-cap",
    "hammer",
    "hand-heart",
    "headphones",
    "heart",
    "hourglass",
    "languages",
    "leaf",
    "medal",
    "moon",
    "palette",
    "pen-tool",
    "rocket",
    "scissors",
    "shield",
    "shield-check",
    "snowflake",
    "sparkles",
    "star",
    "sun",
    "trophy",
    "tv",
    "user-check",
    "user-x",
    "users",
    "wrench",
    "zap",
)


class LabelError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


@dataclass(frozen=True)
class Assignment:
    label_id: int
    assigned_by: str | None
    assigned_at: datetime


def slugify(name: str) -> str:
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:32] or "label"


def _unique_slug(db: Session, name: str, label_id: int | None) -> str:
    base = slugify(name)
    taken = set(
        db.scalars(
            select(MemberLabel.slug).where(
                MemberLabel.slug.startswith(base), MemberLabel.id != (label_id or 0)
            )
        )
    )
    slug, n = base, 2
    while slug in taken:
        slug, n = f"{base}-{n}", n + 1
    return slug


def labels(db: Session, *, include_hidden: bool) -> list[MemberLabel]:
    query = select(MemberLabel).order_by(MemberLabel.position, MemberLabel.id)
    if not include_hidden:
        query = query.where(MemberLabel.visible.is_(True))
    return list(db.scalars(query))


def member_counts(db: Session) -> dict[int, int]:
    rows = db.execute(
        select(MemberLabelAssignment.label_id, func.count()).group_by(
            MemberLabelAssignment.label_id
        )
    ).all()
    return dict(rows)


def username_map(db: Session, *, include_hidden: bool) -> dict[str, list[int]]:
    """Username → label IDs in display order, for members with at least one label."""
    query = (
        select(User.username, MemberLabel.id)
        .join(MemberLabelAssignment, MemberLabelAssignment.user_id == User.id)
        .join(MemberLabel, MemberLabel.id == MemberLabelAssignment.label_id)
        .order_by(User.username, MemberLabel.position, MemberLabel.id)
    )
    if not include_hidden:
        query = query.where(MemberLabel.visible.is_(True))
    out: dict[str, list[int]] = defaultdict(list)
    for username, label_id in db.execute(query):
        out[username].append(label_id)
    return dict(out)


def assignments(db: Session) -> dict[int, list[Assignment]]:
    """User ID → assignments with who added them, in display order (managers)."""
    actor = User.__table__.alias("actor")
    rows = db.execute(
        select(
            MemberLabelAssignment.user_id,
            MemberLabelAssignment.label_id,
            actor.c.username,
            MemberLabelAssignment.assigned_at,
        )
        .join(MemberLabel, MemberLabel.id == MemberLabelAssignment.label_id)
        .outerjoin(actor, actor.c.id == MemberLabelAssignment.assigned_by)
        .order_by(MemberLabel.position, MemberLabel.id)
    ).all()
    out: dict[int, list[Assignment]] = defaultdict(list)
    for user_id, label_id, by, at in rows:
        out[user_id].append(Assignment(label_id, by, at))
    return dict(out)


def member_labels(db: Session, user_id: int, *, include_hidden: bool) -> list[MemberLabel]:
    query = (
        select(MemberLabel)
        .join(MemberLabelAssignment, MemberLabelAssignment.label_id == MemberLabel.id)
        .where(MemberLabelAssignment.user_id == user_id)
        .order_by(MemberLabel.position, MemberLabel.id)
    )
    if not include_hidden:
        query = query.where(MemberLabel.visible.is_(True))
    return list(db.scalars(query))


# ---------------------------------------------------------------- definitions


def _name(db: Session, name: str, label_id: int | None) -> str:
    name = " ".join(name.split())
    if not 1 <= len(name) <= 32:
        raise LabelError(422, "A label name has 1 to 32 characters.")
    clash = db.scalar(
        select(MemberLabel.id).where(
            func.lower(MemberLabel.name) == name.lower(), MemberLabel.id != (label_id or 0)
        )
    )
    if clash is not None:
        raise LabelError(409, f"A label named {name!r} already exists.")
    return name


def _color(value: str) -> str:
    if not COLOR.match(value):
        raise LabelError(422, "A colour is #rrggbb.")
    return value.lower()


def _icon(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    if value not in ICONS:
        raise LabelError(422, f"Unknown icon {value!r}.")
    return value


def _min_points(value: Decimal | float | None) -> Decimal | None:
    if value is None:
        return None
    points = Decimal(str(value))
    if points < 0 or points >= Decimal("100000000"):
        raise LabelError(422, "A minimum is between 0 and 99,999,999.")
    return points.quantize(Decimal("0.01"))


def lock_labels(db: Session) -> None:
    db.execute(select(func.pg_advisory_xact_lock(0x6C61_6265)))


def is_policy_label(label: MemberLabel) -> bool:
    return label.forum_moderator or label.exempt or label.min_points is not None


def create_label(
    db: Session,
    *,
    name: str,
    color: str,
    icon: str | None = None,
    colors_name: bool = False,
    visible: bool = True,
    min_points: Decimal | float | None = None,
    exempt: bool = False,
    forum_moderator: bool = False,
) -> MemberLabel:
    # Serialise creates so two at once can't both pass the limit.
    lock_labels(db)
    if db.scalar(select(func.count()).select_from(MemberLabel)) >= MAX_LABELS:
        raise LabelError(409, f"A site has at most {MAX_LABELS} labels.")
    name = _name(db, name, None)
    label = MemberLabel(
        name=name,
        slug=_unique_slug(db, name, None),
        color=_color(color),
        icon=_icon(icon),
        colors_name=colors_name,
        visible=visible,
        position=(db.scalar(select(func.max(MemberLabel.position))) or 0) + 1,
        min_points=_min_points(min_points),
        exempt=exempt,
        forum_moderator=forum_moderator,
    )
    db.add(label)
    db.flush()
    return label


def update_label(db: Session, label: MemberLabel, **fields) -> MemberLabel:
    """Change the given fields; renaming or recolouring keeps every assignment."""
    if "name" in fields:
        label.name = _name(db, fields["name"], label.id)
        label.slug = _unique_slug(db, label.name, label.id)
    if "color" in fields:
        label.color = _color(fields["color"])
    if "icon" in fields:
        label.icon = _icon(fields["icon"])
    for flag in ("colors_name", "visible", "exempt", "forum_moderator"):
        if flag in fields:
            setattr(label, flag, bool(fields[flag]))
    if "min_points" in fields:
        label.min_points = _min_points(fields["min_points"])
    db.flush()
    return label


def reorder(db: Session, ids: list[int]) -> None:
    """Set the display order. `ids` must name every label once."""
    current = set(db.scalars(select(MemberLabel.id).with_for_update()))
    if len(ids) != len(set(ids)) or set(ids) != current:
        raise LabelError(422, "Send every label's ID once, in the new order.")
    for position, label_id in enumerate(ids, start=1):
        db.get(MemberLabel, label_id).position = position
    db.flush()


# ---------------------------------------------------------------- assignment


def set_member_labels(db: Session, user: User, label_ids: list[int], actor: User) -> None:
    """Make `label_ids` the member's labels. Kept ones keep who added them and when."""
    wanted = set(label_ids)
    if len(wanted) > MAX_PER_MEMBER:
        raise LabelError(422, f"A member has at most {MAX_PER_MEMBER} labels.")
    known = set(db.scalars(select(MemberLabel.id).where(MemberLabel.id.in_(wanted))))
    if known != wanted:
        raise LabelError(422, "Unknown label.")
    # Lock the member's row so two managers editing at once can't pass the limit together.
    db.execute(select(User.id).where(User.id == user.id).with_for_update())
    have = {
        a.label_id: a
        for a in db.scalars(
            select(MemberLabelAssignment).where(MemberLabelAssignment.user_id == user.id)
        )
    }
    for label_id, row in have.items():
        if label_id not in wanted:
            db.delete(row)
    for label_id in wanted - have.keys():
        db.add(MemberLabelAssignment(user_id=user.id, label_id=label_id, assigned_by=actor.id))
    db.flush()
