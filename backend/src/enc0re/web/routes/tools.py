"""Tools module routes (docs/scope/tools.md).

Every route but the settings answers 404 `module_disabled` while the module is
off, for every role. Settings stay reachable so a manager can switch it on.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field

from enc0re import activity
from enc0re.markdown import render
from enc0re.models import Tool, ToolRelease
from enc0re.settings import get_setting, set_setting
from enc0re.tools import (
    MAX_CHANGELOG,
    MAX_DESCRIPTION,
    MAX_NAME,
    MAX_QUERY,
    MAX_TOOLS,
    MAX_URL,
    MAX_VERSION,
    ToolError,
    ToolView,
    acknowledge,
    acknowledge_all,
    acknowledgments,
    active_member_count,
    add_release,
    create_tool,
    edit_release,
    enabled,
    list_tools,
    outdated_counts,
    reorder,
    update_tool,
)
from enc0re.web.deps import Admin, CurrentUser, Db, Manager

router = APIRouter(prefix="/tools", tags=["tools"])


def require_enabled(db: Db) -> None:
    if not enabled(db):
        raise ToolError(404, "module_disabled", "The Tools module is off.")


def require_acknowledgments(db: Db) -> None:
    if not acknowledgments(db):
        raise ToolError(404, "acknowledgments_disabled", "Acknowledgments are off.")


Enabled = [Depends(require_enabled)]
# Slack over the stored limits, so the trimmed text is what gets checked (enc0re.tools).
SLACK = 1000


# ---------------------------------------------------------------- settings


class SettingsOut(BaseModel):
    enabled: bool
    acknowledgments: bool


class SettingsPatch(BaseModel):
    enabled: bool | None = None
    acknowledgments: bool | None = None


def _settings(db: Db) -> SettingsOut:
    return SettingsOut(
        enabled=bool(get_setting(db, "tools.enabled")),
        acknowledgments=bool(get_setting(db, "tools.acknowledgments")),
    )


@router.get("/settings", response_model=SettingsOut)
def get_settings(db: Db, _manager: Admin) -> SettingsOut:
    return _settings(db)


@router.patch("/settings", response_model=SettingsOut)
def patch_settings(body: SettingsPatch, db: Db, manager: Admin) -> SettingsOut:
    keys = ("tools.enabled", "tools.acknowledgments")
    with activity.watch_settings(db, manager, "settings.tools", keys):
        for name in ("enabled", "acknowledgments"):
            value = getattr(body, name)
            if value is not None:
                set_setting(db, f"tools.{name}", value, actor_id=manager.id)
    return _settings(db)


# ---------------------------------------------------------------- reading


class ReleaseOut(BaseModel):
    id: int
    version: str
    changelog: str
    changelog_html: str
    important: bool
    announce: bool
    author: str | None
    created_at: datetime
    edited_by: str | None
    edited_at: datetime | None


class ToolOut(BaseModel):
    id: int
    name: str
    description: str
    description_html: str
    download_url: str | None
    position: int
    releases: list[ReleaseOut]
    # True when there is no release yet, or when acknowledgments are off.
    up_to_date: bool
    # Managers only (0 otherwise): active members who confirmed the newest release.
    up_to_date_count: int = 0


class CountsOut(BaseModel):
    # Tools whose newest release the member hasn't confirmed (0 when acknowledgments are off).
    outdated: int
    # Of those, the ones whose newest release is important.
    important_outdated: int


class ToolsOut(CountsOut):
    tools: list[ToolOut]
    acknowledgments: bool
    # Managers only (0 otherwise): active members, for "N of M up to date".
    member_count: int = 0
    limits: dict[str, int]


def release_out(view) -> ReleaseOut:
    r: ToolRelease = view.release
    return ReleaseOut(
        id=r.id,
        version=r.version,
        changelog=r.changelog,
        changelog_html=render(r.changelog),
        important=r.important,
        announce=r.announce,
        author=view.author,
        created_at=r.created_at,
        edited_by=view.edited_by,
        edited_at=r.edited_at,
    )


def tool_out(view: ToolView, acks: bool) -> ToolOut:
    t = view.tool
    return ToolOut(
        id=t.id,
        name=t.name,
        description=t.description,
        description_html=render(t.description),
        download_url=t.download_url,
        position=t.position,
        releases=[release_out(r) for r in view.releases],
        up_to_date=view.up_to_date or not acks,
        up_to_date_count=view.up_to_date_count,
    )


def counts(db: Db, member_id: int) -> CountsOut:
    if not acknowledgments(db):
        return CountsOut(outdated=0, important_outdated=0)
    outdated, important = outdated_counts(db, member_id)
    return CountsOut(outdated=outdated, important_outdated=important)


@router.get("", response_model=ToolsOut, dependencies=Enabled)
def get_tools(
    db: Db, user: CurrentUser, q: str = Query(default="", max_length=MAX_QUERY)
) -> ToolsOut:
    manager = user.is_staff
    acks = acknowledgments(db)
    views = list_tools(db, user.id, q, counts=manager and acks)
    return ToolsOut(
        tools=[tool_out(v, acks) for v in views],
        acknowledgments=acks,
        member_count=active_member_count(db) if manager and acks else 0,
        limits={
            "tools": MAX_TOOLS,
            "name": MAX_NAME,
            "description": MAX_DESCRIPTION,
            "download_url": MAX_URL,
            "version": MAX_VERSION,
            "changelog": MAX_CHANGELOG,
        },
        **counts(db, user.id).model_dump(),
    )


# ---------------------------------------------------------------- acknowledgments


class AckIn(BaseModel):
    # The newest release the page showed; required when acked is true.
    release_id: int | None = None
    acked: bool = True


class AckAllIn(BaseModel):
    # Tool id -> the newest release id the page showed.
    releases: dict[int, int] = Field(max_length=MAX_TOOLS)


def _tool(db: Db, tool_id: int) -> Tool:
    tool = db.get(Tool, tool_id)
    if tool is None:
        raise ToolError(404, "not_found", "No such tool.")
    return tool


def _release(db: Db, release_id: int) -> ToolRelease:
    release = db.get(ToolRelease, release_id)
    if release is None:
        raise ToolError(404, "not_found", "No such release.")
    return release


@router.put(
    "/{tool_id}/ack",
    response_model=CountsOut,
    dependencies=[*Enabled, Depends(require_acknowledgments)],
)
def put_ack(tool_id: int, body: AckIn, db: Db, user: CurrentUser) -> CountsOut:
    acknowledge(db, user, _tool(db, tool_id), body.release_id, body.acked)
    return counts(db, user.id)


@router.post(
    "/ack-all",
    response_model=CountsOut,
    dependencies=[*Enabled, Depends(require_acknowledgments)],
)
def post_ack_all(body: AckAllIn, db: Db, user: CurrentUser) -> CountsOut:
    acknowledge_all(db, user, body.releases)
    return counts(db, user.id)


# ---------------------------------------------------------------- managers: tools


class ToolIn(BaseModel):
    name: str = Field(max_length=MAX_NAME + SLACK)
    description: str = Field(default="", max_length=MAX_DESCRIPTION + SLACK)
    download_url: str | None = Field(default=None, max_length=MAX_URL + SLACK)


class ToolPatch(BaseModel):
    name: str | None = Field(default=None, max_length=MAX_NAME + SLACK)
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION + SLACK)
    # Send null or "" to remove the link.
    download_url: str | None = Field(default=None, max_length=MAX_URL + SLACK)


class OrderIn(BaseModel):
    ids: list[int] = Field(max_length=MAX_TOOLS)


class ToolSavedOut(BaseModel):
    id: int
    name: str
    description: str
    download_url: str | None
    position: int


def saved(tool: Tool) -> ToolSavedOut:
    return ToolSavedOut.model_validate(tool, from_attributes=True)


@router.post(
    "", response_model=ToolSavedOut, status_code=status.HTTP_201_CREATED, dependencies=Enabled
)
def post_tool(body: ToolIn, db: Db, manager: Manager) -> ToolSavedOut:
    tool = create_tool(db, body.name, body.description, body.download_url)
    db.flush()
    activity.record(db, manager, "tool.created", ("tool", tool.id, tool.name))
    return saved(tool)


TOOL_FIELDS = ("name", "description", "download_url")


def _release_target(db: Db, release: ToolRelease) -> tuple[str, int, str]:
    tool = db.get(Tool, release.tool_id)
    return ("tool_release", release.id, f"{tool.name if tool else 'tool'} {release.version}")


@router.patch("/{tool_id}", response_model=ToolSavedOut, dependencies=Enabled)
def patch_tool(tool_id: int, body: ToolPatch, db: Db, manager: Manager) -> ToolSavedOut:
    fields = body.model_dump(exclude_unset=True)
    # null only clears the link; a null name or description means "unchanged".
    fields = {k: v for k, v in fields.items() if v is not None or k == "download_url"}
    tool = _tool(db, tool_id)
    before = {f: getattr(tool, f) for f in TOOL_FIELDS}
    update_tool(db, tool, **fields)
    diff = activity.changes(
        before, {f: getattr(tool, f) for f in TOOL_FIELDS}, long=("description",)
    )
    if diff:
        activity.record(db, manager, "tool.edited", ("tool", tool.id, tool.name), changes=diff)
    return saved(tool)


@router.delete("/{tool_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=Enabled)
def delete_tool(tool_id: int, db: Db, manager: Manager) -> None:
    tool = _tool(db, tool_id)
    activity.record(db, manager, "tool.deleted", ("tool", tool.id, tool.name))
    db.delete(tool)


@router.put("/order", status_code=status.HTTP_204_NO_CONTENT, dependencies=Enabled)
def put_order(body: OrderIn, db: Db, manager: Manager) -> None:
    reorder(db, body.ids)
    activity.record(db, manager, "tool.reordered")


# ---------------------------------------------------------------- managers: releases


class ReleaseIn(BaseModel):
    version: str = Field(max_length=MAX_VERSION + SLACK)
    changelog: str = Field(max_length=MAX_CHANGELOG + SLACK)
    important: bool = False
    # Carried in tool.released; announcers skip the release when false (decision 3).
    announce: bool = True


class ReleasePatch(BaseModel):
    version: str | None = Field(default=None, max_length=MAX_VERSION + SLACK)
    changelog: str | None = Field(default=None, max_length=MAX_CHANGELOG + SLACK)
    important: bool | None = None


class ReleaseSavedOut(BaseModel):
    id: int
    tool_id: int
    version: str
    changelog: str
    important: bool
    announce: bool
    created_at: datetime
    edited_at: datetime | None


@router.post(
    "/{tool_id}/releases",
    response_model=ReleaseSavedOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=Enabled,
)
def post_release(tool_id: int, body: ReleaseIn, db: Db, manager: Manager) -> ReleaseSavedOut:
    release = add_release(
        db,
        manager,
        _tool(db, tool_id),
        body.version,
        body.changelog,
        important=body.important,
        announce=body.announce,
    )
    db.flush()
    activity.record(
        db,
        manager,
        "tool.release_published",
        _release_target(db, release),
        important=release.important or None,
    )
    return ReleaseSavedOut.model_validate(release, from_attributes=True)


@router.patch("/releases/{release_id}", response_model=ReleaseSavedOut, dependencies=Enabled)
def patch_release(release_id: int, body: ReleasePatch, db: Db, manager: Manager) -> ReleaseSavedOut:
    fields = {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}
    release = _release(db, release_id)
    keys = ("version", "changelog", "important")
    before = {k: getattr(release, k) for k in keys}
    edit_release(db, manager, release, **fields)
    diff = activity.changes(before, {k: getattr(release, k) for k in keys}, long=("changelog",))
    if diff:
        activity.record(
            db, manager, "tool.release_edited", _release_target(db, release), changes=diff
        )
    return ReleaseSavedOut.model_validate(release, from_attributes=True)


@router.delete(
    "/releases/{release_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=Enabled
)
def delete_release(release_id: int, db: Db, manager: Manager) -> None:
    release = _release(db, release_id)
    activity.record(db, manager, "tool.release_deleted", _release_target(db, release))
    db.delete(release)


# ---------------------------------------------------------------- Markdown preview


class PreviewIn(BaseModel):
    text: str = Field(max_length=MAX_CHANGELOG + SLACK)


class PreviewOut(BaseModel):
    html: str


@router.post("/preview", response_model=PreviewOut, dependencies=Enabled)
def preview(body: PreviewIn, _manager: Manager) -> PreviewOut:
    return PreviewOut(html=render(body.text))
