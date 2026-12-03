"""Tools module (docs/scope/tools.md).

Managers keep a list of tools, each with versioned releases. A member ticks
"I'm up to date" on a tool, which records its newest release; they stay up to
date while that release is the newest, so a new release unchecks everyone at
once without touching their rows. A new release publishes `tool.released`
(consumer contract 1.2) for announcers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from enc0re.event_types import TOOL_RELEASED
from enc0re.models import Tool, ToolAck, ToolRelease, User
from enc0re.outbox import iso, publish_event
from enc0re.settings import get_setting

MAX_TOOLS = 200
MAX_NAME = 100
MAX_DESCRIPTION = 10_000
MAX_URL = 500
MAX_VERSION = 50
MAX_CHANGELOG = 20_000
MAX_QUERY = 200


class ToolError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message}


def enabled(db: Session) -> bool:
    return bool(get_setting(db, "tools.enabled"))


def acknowledgments(db: Session) -> bool:
    """Whether "I'm up to date" tracking is on (decision 1)."""
    return enabled(db) and bool(get_setting(db, "tools.acknowledgments"))


def _latest_of_tool():
    """The newest release id of the outer query's tool."""
    return (
        select(func.max(ToolRelease.id))
        .where(ToolRelease.tool_id == Tool.id)
        .correlate(Tool)
        .scalar_subquery()
    )


def latest_release_id(db: Session, tool_id: int) -> int | None:
    return db.scalar(select(func.max(ToolRelease.id)).where(ToolRelease.tool_id == tool_id))


def outdated_counts(db: Session, member_id: int) -> tuple[int, int]:
    """(tools whose newest release the member hasn't confirmed, how many of
    those newest releases are marked important)."""
    latest = _latest_of_tool()
    confirmed = (
        select(ToolAck.id)
        .where(
            ToolAck.member_id == member_id,
            ToolAck.tool_id == Tool.id,
            ToolAck.release_id == latest,
        )
        .exists()
    )
    important = (
        select(ToolRelease.id).where(ToolRelease.id == latest, ToolRelease.important).exists()
    )
    total, flagged = db.execute(
        select(func.count(), func.coalesce(func.sum(case((important, 1), else_=0)), 0))
        .select_from(Tool)
        .where(latest.is_not(None), ~confirmed)
    ).one()
    return int(total), int(flagged)


# ---------------------------------------------------------------- reading


@dataclass
class ReleaseView:
    release: ToolRelease
    author: str | None
    edited_by: str | None


@dataclass
class ToolView:
    tool: Tool
    releases: list[ReleaseView] = field(default_factory=list)
    acked_release_id: int | None = None
    up_to_date_count: int = 0

    @property
    def latest(self) -> ToolRelease | None:
        return self.releases[0].release if self.releases else None

    @property
    def up_to_date(self) -> bool:
        latest = self.latest
        return latest is None or self.acked_release_id == latest.id


def active_member_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.is_active)) or 0


def list_tools(db: Session, member_id: int, q: str = "", *, counts: bool = False) -> list[ToolView]:
    """Tools in manager order with their releases, newest first. `q` matches
    name, description, any release's version or changelog (case ignored)."""
    query = select(Tool).order_by(Tool.position, Tool.id)
    q = q.strip()[:MAX_QUERY]
    if q:
        pattern = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        in_release = select(ToolRelease.tool_id).where(
            or_(
                ToolRelease.version.ilike(pattern, escape="\\"),
                ToolRelease.changelog.ilike(pattern, escape="\\"),
            )
        )
        query = query.where(
            or_(
                Tool.name.ilike(pattern, escape="\\"),
                Tool.description.ilike(pattern, escape="\\"),
                Tool.id.in_(in_release),
            )
        )
    views = {t.id: ToolView(tool=t) for t in db.scalars(query)}
    if not views:
        return []
    author = User.__table__.alias("author")
    editor = User.__table__.alias("editor")
    rows = db.execute(
        select(ToolRelease, author.c.username, editor.c.username)
        .outerjoin(author, author.c.id == ToolRelease.author_id)
        .outerjoin(editor, editor.c.id == ToolRelease.edited_by)
        .where(ToolRelease.tool_id.in_(list(views)))
        .order_by(ToolRelease.id.desc())
    )
    for release, author_name, editor_name in rows:
        views[release.tool_id].releases.append(ReleaseView(release, author_name, editor_name))
    for tool_id, release_id in db.execute(
        select(ToolAck.tool_id, ToolAck.release_id).where(
            ToolAck.member_id == member_id, ToolAck.tool_id.in_(list(views))
        )
    ):
        views[tool_id].acked_release_id = release_id
    if counts:
        latest_ids = {v.latest.id: v for v in views.values() if v.latest}
        if latest_ids:
            for release_id, n in db.execute(
                select(ToolAck.release_id, func.count())
                .join(User, User.id == ToolAck.member_id)
                .where(ToolAck.release_id.in_(list(latest_ids)), User.is_active)
                .group_by(ToolAck.release_id)
            ):
                latest_ids[release_id].up_to_date_count = n
    return list(views.values())


# ---------------------------------------------------------------- managers: tools


def _text(value: str, name: str, limit: int, *, required: bool) -> str:
    value = value.strip()
    if required and not value:
        raise ToolError(422, "invalid", f"{name} is required.")
    if len(value) > limit:
        raise ToolError(422, "invalid", f"{name} is at most {limit} characters.")
    return value


def _url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    parts = urlsplit(value)
    if (
        len(value) > MAX_URL
        or parts.scheme not in ("http", "https")
        or not parts.netloc
        or any(c.isspace() for c in value)
    ):
        raise ToolError(
            422,
            "invalid",
            f"The download link must be an http(s) URL of at most {MAX_URL} characters.",
        )
    return value


def _check_name(db: Session, name: str, tool_id: int | None) -> None:
    clash = db.scalar(
        select(Tool.id).where(func.lower(Tool.name) == name.lower(), Tool.id != (tool_id or 0))
    )
    if clash is not None:
        raise ToolError(409, "name_taken", f"A tool named {name!r} already exists.")


def create_tool(db: Session, name: str, description: str, download_url: str | None) -> Tool:
    # One manager at a time, so the count and the unique name hold.
    db.execute(select(func.pg_advisory_xact_lock(7_340_009)))
    if (db.scalar(select(func.count()).select_from(Tool)) or 0) >= MAX_TOOLS:
        raise ToolError(409, "limit_reached", f"At most {MAX_TOOLS} tools.")
    name = _text(name, "Name", MAX_NAME, required=True)
    _check_name(db, name, None)
    position = (db.scalar(select(func.max(Tool.position))) or 0) + 1
    tool = Tool(
        name=name,
        description=_text(description, "Description", MAX_DESCRIPTION, required=False),
        download_url=_url(download_url),
        position=position,
    )
    db.add(tool)
    db.flush()
    return tool


def update_tool(db: Session, tool: Tool, **fields: Any) -> Tool:
    db.execute(select(func.pg_advisory_xact_lock(7_340_009)))
    if "name" in fields:
        name = _text(fields["name"], "Name", MAX_NAME, required=True)
        _check_name(db, name, tool.id)
        tool.name = name
    if "description" in fields:
        tool.description = _text(
            fields["description"], "Description", MAX_DESCRIPTION, required=False
        )
    if "download_url" in fields:
        tool.download_url = _url(fields["download_url"])
    tool.updated_at = func.now()
    db.flush()
    db.refresh(tool)
    return tool


def reorder(db: Session, ids: list[int]) -> None:
    existing = set(db.scalars(select(Tool.id)))
    if len(ids) != len(set(ids)) or set(ids) != existing:
        raise ToolError(422, "invalid", "Send every tool's id exactly once.")
    for position, tool_id in enumerate(ids, start=1):
        db.execute(update(Tool).where(Tool.id == tool_id).values(position=position))


# ---------------------------------------------------------------- managers: releases


def _check_version(db: Session, tool_id: int, version: str, release_id: int | None) -> None:
    clash = db.scalar(
        select(ToolRelease.id).where(
            ToolRelease.tool_id == tool_id,
            ToolRelease.version == version,
            ToolRelease.id != (release_id or 0),
        )
    )
    if clash is not None:
        raise ToolError(409, "version_taken", f"Version {version!r} already exists for this tool.")


def add_release(
    db: Session,
    author: User,
    tool: Tool,
    version: str,
    changelog: str,
    *,
    important: bool = False,
    announce: bool = True,
) -> ToolRelease:
    # Lock the tool so two releases can't take the same version at once.
    db.execute(select(Tool.id).where(Tool.id == tool.id).with_for_update())
    version = _text(version, "Version", MAX_VERSION, required=True)
    _check_version(db, tool.id, version, None)
    release = ToolRelease(
        tool_id=tool.id,
        version=version,
        changelog=_text(changelog, "Changelog", MAX_CHANGELOG, required=True),
        important=important,
        announce=announce,
        author_id=author.id,
    )
    db.add(release)
    db.flush()
    db.refresh(release)
    publish_event(
        db,
        TOOL_RELEASED,
        tool={
            "id": tool.id,
            "name": tool.name,
            "download_url": tool.download_url,
            "path": f"/tools#tool-{tool.id}",
        },
        release={
            "id": release.id,
            "version": release.version,
            "important": release.important,
            "announce": release.announce,
            "changelog": release.changelog,
            "author": author.username,
            "created_at": iso(release.created_at),
        },
    )
    return release


def edit_release(db: Session, editor: User, release: ToolRelease, **fields: Any) -> ToolRelease:
    """Change a release's text or importance. Publishes nothing (scope: no edit events)."""
    db.execute(select(Tool.id).where(Tool.id == release.tool_id).with_for_update())
    if "version" in fields:
        version = _text(fields["version"], "Version", MAX_VERSION, required=True)
        _check_version(db, release.tool_id, version, release.id)
        release.version = version
    if "changelog" in fields:
        release.changelog = _text(fields["changelog"], "Changelog", MAX_CHANGELOG, required=True)
    if "important" in fields:
        release.important = bool(fields["important"])
    release.edited_at = func.now()
    release.edited_by = editor.id
    db.flush()
    db.refresh(release)
    return release


# ---------------------------------------------------------------- members: acknowledgments


def _stale() -> ToolError:
    return ToolError(409, "tool_updated", "A newer release came out. Reload to see it.")


def acknowledge(db: Session, member: User, tool: Tool, release_id: int | None, acked: bool) -> None:
    """Tick (record the newest release) or untick "I'm up to date". A tick must
    name the release the member saw, so nobody confirms one they haven't seen."""
    if not acked:
        db.execute(
            delete(ToolAck).where(ToolAck.member_id == member.id, ToolAck.tool_id == tool.id)
        )
        return
    latest = latest_release_id(db, tool.id)
    if latest is None:
        raise ToolError(409, "no_releases", "This tool has no releases yet.")
    if release_id != latest:
        raise _stale()
    _upsert(db, member.id, {tool.id: latest})


def acknowledge_all(db: Session, member: User, shown: dict[int, int]) -> None:
    """Confirm exactly the releases the page showed, or nothing."""
    if not shown:
        return
    latest = dict(
        db.execute(
            select(ToolRelease.tool_id, func.max(ToolRelease.id))
            .where(ToolRelease.tool_id.in_(list(shown)))
            .group_by(ToolRelease.tool_id)
        ).all()
    )
    if any(latest.get(tool_id) != release_id for tool_id, release_id in shown.items()):
        raise _stale()
    _upsert(db, member.id, latest)


def _upsert(db: Session, member_id: int, releases: dict[int, int]) -> None:
    stmt = insert(ToolAck).values(
        [
            {"member_id": member_id, "tool_id": tool_id, "release_id": release_id}
            for tool_id, release_id in releases.items()
        ]
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=[ToolAck.member_id, ToolAck.tool_id],
            set_={"release_id": stmt.excluded.release_id, "acked_at": func.now()},
        )
    )
