"""Manager activity log (docs/scope/activity-log.md).

`record()` adds an entry in the caller's transaction, so an action that rolls
back leaves none. Every action key is listed in `ACTIONS` with its area and a
sentence; `{target}` in the sentence is where the page puts the target's name.

`changes()` builds the `{field: [before, after]}` details of an edit. Long text
(custom CSS, Markdown, variant profiles) is recorded as `{field: None}`: the
log says it changed but does not keep the text (decision 4). Secrets never go
into details.
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from enc0re.models import ActivityEntry, CatalogTitle, Claim, User
from enc0re.settings import get_setting

AREAS = (
    "settings",
    "members",
    "labels",
    "claims",
    "releases",
    "sources",
    "blocks",
    "contribution",
    "tools",
    "forum",
)

AREA_NAMES = {
    "settings": "Settings",
    "members": "Members",
    "labels": "Member labels",
    "claims": "Claims",
    "releases": "Releases",
    "sources": "Sources",
    "blocks": "Blocked titles",
    "contribution": "Contribution",
    "tools": "Tools",
    "forum": "Forum",
}


@dataclass(frozen=True)
class Action:
    area: str
    sentence: str


ACTIONS: dict[str, Action] = {
    # Settings
    "settings.group": Action("settings", "changed the group settings"),
    "settings.variant_profile": Action("settings", "applied variant profile {target}"),
    "settings.branding": Action("settings", "changed the branding"),
    "settings.branding_image": Action("settings", "changed the {target}"),
    "settings.points_report": Action("settings", "changed the weekly points report"),
    "settings.logs_config": Action("settings", "changed how long log entries are kept"),
    "settings.theming": Action("settings", "changed the theme settings"),
    "settings.theme_created": Action("settings", "added theme {target}"),
    "settings.theme_edited": Action("settings", "edited theme {target}"),
    "settings.theme_deleted": Action("settings", "deleted theme {target}"),
    "settings.asset_uploaded": Action("settings", "uploaded file {target}"),
    "settings.asset_deleted": Action("settings", "deleted file {target}"),
    "settings.catalog_refresh": Action("settings", "asked for a catalog refresh"),
    "settings.core_task_requested": Action("settings", "requested a core worker task"),
    "settings.contribution": Action("settings", "changed the contribution settings"),
    "settings.tools": Action("settings", "changed the Tools settings"),
    "settings.forum": Action("settings", "changed the forum settings"),
    "settings.requests": Action("settings", "changed the request settings"),
    # Members
    "member.invited": Action("members", "created an invite link {target}"),
    "member.invite_revoked": Action("members", "revoked invite link {target}"),
    "member.password_reset": Action("members", "reset the password for {target}"),
    "member.password_changed": Action("members", "changed their password"),
    "member.reset_link": Action("members", "issued a password reset link for {target}"),
    "member.reset_request_dismissed": Action(
        "members", "dismissed the password reset request of {target}"
    ),
    "member.admin_created": Action("members", "created Admin account {target}"),
    "member.imported": Action("members", "imported account {target}"),
    "member.username_changed": Action("members", "renamed {target}"),
    "member.email_changed": Action("members", "updated the contact email for {target}"),
    "member.role_changed": Action("members", "changed the role of {target}"),
    "member.deactivated": Action("members", "deactivated {target}"),
    "member.reactivated": Action("members", "reactivated {target}"),
    "member.avatar_removed": Action("members", "removed the avatar of {target}"),
    "member.labels_set": Action("members", "changed the labels of {target}"),
    "member.token_revoked": Action("members", "revoked an API token of {target}"),
    "member.two_factor_reset": Action("members", "reset the two-factor login of {target}"),
    # Labels
    "label.created": Action("labels", "added label {target}"),
    "label.edited": Action("labels", "edited label {target}"),
    "label.deleted": Action("labels", "deleted label {target}"),
    "label.reordered": Action("labels", "reordered the labels"),
    # Claims
    "claim.extended": Action("claims", "extended claim {target}"),
    "claim.canceled": Action("claims", "cancelled claim {target}"),
    "claim.completed": Action("claims", "completed claim {target} by hand"),
    "claim.completion_declined": Action("claims", "declined completion of claim {target}"),
    "claim.edited": Action("claims", "edited claim {target}"),
    "claim.deleted": Action("claims", "deleted claim {target}"),
    # Releases
    "sighting.dismissed": Action("releases", "dismissed sighting {target}"),
    "sighting.confirmed": Action("releases", "confirmed sighting {target}"),
    "sighting.resolved": Action("releases", "resolved sighting {target}"),
    "sighting.resolution_cleared": Action(
        "releases", "cleared the resolution of sighting {target}"
    ),
    "sighting.rematched": Action("releases", "matched sighting {target} again"),
    "sighting.bulk_dismissed": Action("releases", "dismissed {target}"),
    "sighting.bulk_rematched": Action("releases", "matched {target} again"),
    "sighting.bulk_resolved": Action("releases", "resolved {target}"),
    "request.title_set": Action("releases", "set the title of request {target}"),
    "request.dismissed": Action("releases", "dismissed request {target}"),
    "delivery.retried": Action("releases", "retried delivery {target}"),
    # Sources
    "source.created": Action("sources", "added source {target}"),
    "source.edited": Action("sources", "edited source {target}"),
    "source.token_rotated": Action("sources", "rotated the token of source {target}"),
    "source.job_requested": Action("sources", "queued a job for source {target}"),
    # Blocked titles
    "block.set": Action("blocks", "blocked {target}"),
    "block.edited": Action("blocks", "edited the block on {target}"),
    "block.removed": Action("blocks", "unblocked {target}"),
    # Contribution
    "contribution.adjusted": Action("contribution", "adjusted the points of {target}"),
    "contribution.value_set": Action("contribution", "set a contribution value for {target}"),
    "contribution.recomputed": Action("contribution", "recomputed the points of {target}"),
    "contribution.imported": Action("contribution", "imported the points of {target}"),
    # Tools
    "tool.created": Action("tools", "added tool {target}"),
    "tool.edited": Action("tools", "edited tool {target}"),
    "tool.deleted": Action("tools", "deleted tool {target}"),
    "tool.reordered": Action("tools", "reordered the tools"),
    "tool.release_published": Action("tools", "published release {target}"),
    "tool.release_edited": Action("tools", "edited release {target}"),
    "tool.release_deleted": Action("tools", "deleted release {target}"),
    # Forum
    "forum.category_created": Action("forum", "added forum category {target}"),
    "forum.category_edited": Action("forum", "edited forum category {target}"),
    "forum.category_deleted": Action("forum", "deleted forum category {target}"),
    "forum.categories_reordered": Action("forum", "reordered the forum categories"),
    "forum.topic_moderated": Action("forum", "moderated topic {target}"),
    "forum.topic_deleted": Action("forum", "deleted topic {target}"),
    "forum.post_edited": Action("forum", "edited a post in {target}"),
    "forum.post_removed": Action("forum", "removed a post in {target}"),
    "forum.post_restored": Action("forum", "restored a post in {target}"),
}

# Target types and the page each links to (the frontend builds the link).
TARGET_TYPES = (
    "site",
    "member",
    "invite",
    "label",
    "claim",
    "sighting",
    "request",
    "delivery",
    "source",
    "movie",
    "tv",
    "theme",
    "asset",
    "tool",
    "tool_release",
    "forum_category",
    "forum_topic",
    "contribution_entry",
)

PAGE_SIZE = 50

SITE = ("site", None, "")


def _plain(value: Any) -> Any:
    """JSON-ready: numbers stay numbers, times become ISO text."""
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    return value


def changes(
    before: dict[str, Any], after: dict[str, Any], long: Iterable[str] = ()
) -> dict[str, Any]:
    """The fields that differ: `[before, after]`, or None for long text."""
    long = set(long)
    out: dict[str, Any] = {}
    for key in after:
        if before.get(key) != after[key]:
            out[key] = None if key in long else [before.get(key), after[key]]
    return out


def record(
    db: Session,
    actor: User | None,
    action: str,
    target: tuple[str, int | None, str] = SITE,
    **details: Any,
) -> ActivityEntry:
    """Add an entry in the caller's transaction. `target` is (type, id, label)."""
    if action not in ACTIONS:
        raise KeyError(f"unknown activity action {action!r}")
    target_type, target_id, target_label = target
    if target_type not in TARGET_TYPES:
        raise KeyError(f"unknown activity target type {target_type!r}")
    entry = ActivityEntry(
        actor_id=actor.id if actor else None,
        actor_name=actor.username if actor else "Server operator",
        action=action,
        target_type=target_type,
        target_id=target_id,
        target_label=target_label,
        details={k: _plain(v) for k, v in details.items() if v is not None},
    )
    db.add(entry)
    return entry


@contextmanager
def watch_settings(
    db: Session,
    actor: User,
    action: str,
    keys: Iterable[str],
    long: Iterable[str] = (),
) -> Iterator[None]:
    """Record one entry for the settings among `keys` that the block changed.

    Nothing is recorded when nothing changed (a save without edits)."""
    keys = list(keys)
    before = {k: get_setting(db, k) for k in keys}
    yield
    db.flush()
    after = {k: get_setting(db, k) for k in keys}
    diff = changes(before, after, long)
    if diff:
        record(db, actor, action, changes=diff)


def member_target(user: User) -> tuple[str, int, str]:
    return ("member", user.id, user.username)


def work_label(title: str | None, media_type: str, tmdb_id: int, season: int | None) -> str:
    """A title's name for a target label, with the season when there is one."""
    name = title or f"{media_type} {tmdb_id}"
    return name if season is None else f"{name} season {season}"


def title_target(
    db: Session, media_type: str, tmdb_id: int, season: int | None = None
) -> tuple[str, int, str]:
    """A catalog title (target type = its media type), with the season in the label."""
    name = db.scalar(
        select(CatalogTitle.title).where(
            CatalogTitle.media_type == media_type, CatalogTitle.tmdb_id == tmdb_id
        )
    )
    return (media_type, tmdb_id, work_label(name, media_type, tmdb_id, season))


def claim_target(claim: Claim) -> tuple[str, int, str]:
    label = work_label(claim.title_snapshot, claim.media_type, claim.tmdb_id, claim.season_number)
    return ("claim", claim.id, label)


def claim_details(db: Session, claim: Claim) -> dict[str, Any]:
    """Whose claim and which variant, for the entry's details."""
    owner = db.get(User, claim.member_id)
    return {"owner": owner.username if owner else None, "variant": claim.variant_key}


# ---------------------------------------------------------------- reading


@dataclass
class Filter:
    area: str | None = None
    actor_id: int | None = None
    target_type: str | None = None
    target_id: int | None = None
    since: datetime | None = None
    until: datetime | None = None


def _filtered(stmt: Select, f: Filter) -> Select:
    if f.area is not None:
        stmt = stmt.where(
            ActivityEntry.action.in_([k for k, a in ACTIONS.items() if a.area == f.area])
        )
    if f.actor_id is not None:
        stmt = stmt.where(ActivityEntry.actor_id == f.actor_id)
    if f.target_type is not None:
        stmt = stmt.where(ActivityEntry.target_type == f.target_type)
        if f.target_id is not None:
            stmt = stmt.where(ActivityEntry.target_id == f.target_id)
    if f.since is not None:
        stmt = stmt.where(ActivityEntry.at >= f.since)
    if f.until is not None:
        stmt = stmt.where(ActivityEntry.at < f.until)
    return stmt


def list_entries(
    db: Session, f: Filter, page: int = 1, page_size: int = PAGE_SIZE
) -> tuple[list[ActivityEntry], int]:
    """Newest first, and the total that matches."""
    total = db.scalar(_filtered(select(func.count()).select_from(ActivityEntry), f)) or 0
    rows = db.scalars(
        _filtered(select(ActivityEntry), f)
        .order_by(ActivityEntry.at.desc(), ActivityEntry.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return list(rows), total


def target_label(db: Session, target_type: str, target_id: int | None) -> str | None:
    """The newest name recorded for a target, for the filter's heading."""
    stmt = select(ActivityEntry.target_label).where(ActivityEntry.target_type == target_type)
    if target_id is not None:
        stmt = stmt.where(ActivityEntry.target_id == target_id)
    return db.scalar(stmt.order_by(ActivityEntry.at.desc(), ActivityEntry.id.desc()).limit(1))


def actors(db: Session) -> list[tuple[int, str]]:
    """Accounts that have entries, for the filter: (id, current username).
    A deleted account's entries keep its name but can't be filtered by it."""
    rows = db.execute(
        select(User.id, User.username).where(
            select(ActivityEntry.id).where(ActivityEntry.actor_id == User.id).exists()
        )
    ).all()
    return sorted(((r[0], r[1]) for r in rows), key=lambda a: a[1].lower())
