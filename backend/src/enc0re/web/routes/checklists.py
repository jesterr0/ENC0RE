"""Signed-in checklist routes. List permissions also apply to export and sharing."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Request, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select

from enc0re.checklists import (
    MAX_DESCRIPTION,
    MAX_ITEMS,
    MAX_NOTE,
    MAX_TITLE,
    Access,
    export_tasks,
    items_for,
    lock_list,
    parse_items,
    visible_lists,
)
from enc0re.models import Checklist, ChecklistItem, ChecklistMember, User
from enc0re.web.deps import CurrentUser, Db

Visibility = Literal["private", "group"]
RowId = Annotated[int, Path(ge=1, le=2**63 - 1)]
# PostgreSQL text columns cannot store NUL.
TEXT_PATTERN = r"^[^\x00]*$"
ListName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=TEXT_PATTERN),
]
Description = Annotated[str, StringConstraints(max_length=MAX_DESCRIPTION, pattern=TEXT_PATTERN)]
ItemTitle = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=MAX_TITLE, pattern=TEXT_PATTERN
    ),
]
ItemNote = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=MAX_NOTE, pattern=TEXT_PATTERN)
]


router = APIRouter(prefix="/lists", tags=["checklists"])


class ChecklistIn(BaseModel):
    name: ListName
    description: Description = ""
    visibility: Visibility = "private"


class ChecklistInfo(BaseModel):
    name: ListName
    description: Description


class VisibilityIn(BaseModel):
    visibility: Visibility


class BulkIn(BaseModel):
    text: str = Field(min_length=1, max_length=1_000_000, pattern=TEXT_PATTERN)


class ItemPatch(BaseModel):
    title: ItemTitle | None = None
    note: ItemNote | None = None
    done: bool | None = None


class ShareIn(BaseModel):
    username: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=2, max_length=64, pattern=TEXT_PATTERN),
    ]
    can_edit: bool = False


class ChecklistOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str
    visibility: Visibility
    updated_at: datetime


class ChecklistSummary(ChecklistOut):
    owner: str | None


class ChecklistCard(ChecklistSummary):
    item_count: int
    done_count: int


class ItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    note: str
    done: bool


class ShareOut(BaseModel):
    user_id: int
    username: str
    can_edit: bool


class ChecklistDetail(ChecklistSummary):
    can_edit: bool
    can_manage: bool
    items: list[ItemOut]
    members: list[ShareOut]


def _access(
    db: Db, user: User, list_id: int, *, edit: bool = False, manage: bool = False
) -> tuple[Checklist, str | None, Access]:
    lock_list(db, list_id, write=edit or manage)
    row = db.execute(visible_lists(user).where(Checklist.id == list_id)).one_or_none()
    if row is None:
        raise HTTPException(404, "Checklist not found.")
    checklist, owner, can_edit, can_manage = row
    if manage and not can_manage:
        raise HTTPException(403, "Only the owner or authorized staff can manage this checklist.")
    if edit and not can_edit:
        raise HTTPException(403, "You have view-only access to this checklist.")
    return checklist, owner, Access(can_edit, can_manage)


def _item(db: Db, list_id: int, item_id: int) -> ChecklistItem:
    item = db.scalar(
        select(ChecklistItem).where(
            ChecklistItem.id == item_id, ChecklistItem.checklist_id == list_id
        )
    )
    if item is None:
        raise HTTPException(404, "Checklist item not found.")
    return item


# Open lists check for changes every few seconds. Every change to a list sets its
# updated_at, so an ETag built from it (and from what decides this member's view)
# lets an unchanged list answer 304 without reading its items.


def _unchanged(request: Request, etag: str) -> Response | None:
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return None


def _member_tag(user: User) -> str:
    return f"{user.id}.{user.role}"


def _count(*where):
    return (
        select(func.count())
        .where(ChecklistItem.checklist_id == Checklist.id, *where)
        .correlate(Checklist)
        .scalar_subquery()
    )


@router.get("", response_model=list[ChecklistCard])
def index(request: Request, response: Response, db: Db, user: CurrentUser):
    visible = visible_lists(user).subquery()
    count, latest = db.execute(select(func.count(), func.max(visible.c.updated_at))).one()
    stamp = latest.timestamp() if latest else 0
    etag = f'W/"lists.{count}.{stamp}.{_member_tag(user)}"'
    if (unchanged := _unchanged(request, etag)) is not None:
        return unchanged
    response.headers["ETag"] = etag
    rows = db.execute(
        visible_lists(user)
        .add_columns(_count(), _count(ChecklistItem.done.is_(True)))
        .order_by(Checklist.updated_at.desc(), Checklist.id.desc())
    )
    return [
        ChecklistCard(
            **ChecklistOut.model_validate(checklist).model_dump(),
            owner=owner,
            item_count=items,
            done_count=done,
        )
        for checklist, owner, _, _, items, done in rows
    ]


@router.post("", response_model=ChecklistOut, status_code=201)
def create(body: ChecklistIn, db: Db, user: CurrentUser) -> Checklist:
    checklist = Checklist(
        owner_id=user.id,
        name=" ".join(body.name.splitlines()),
        description=body.description.strip(),
        visibility=body.visibility,
    )
    db.add(checklist)
    db.flush()
    return checklist


@router.get("/{list_id}", response_model=ChecklistDetail)
def detail(list_id: RowId, request: Request, response: Response, db: Db, user: CurrentUser):
    checklist, owner, access = _access(db, user, list_id)
    etag = (
        f'W/"list.{list_id}.{checklist.updated_at.timestamp()}.{_member_tag(user)}'
        f'.{int(access.can_edit)}{int(access.can_manage)}"'
    )
    if (unchanged := _unchanged(request, etag)) is not None:
        return unchanged
    response.headers["ETag"] = etag
    members = []
    if access.can_manage:
        rows = db.execute(
            select(ChecklistMember.user_id, User.username, ChecklistMember.can_edit)
            .join(User, User.id == ChecklistMember.user_id)
            .where(ChecklistMember.checklist_id == list_id)
            .order_by(func.lower(User.username))
        )
        members = [ShareOut(user_id=id_, username=name, can_edit=edit) for id_, name, edit in rows]
    return ChecklistDetail(
        **ChecklistOut.model_validate(checklist).model_dump(),
        owner=owner,
        can_edit=access.can_edit,
        can_manage=access.can_manage,
        items=[ItemOut.model_validate(item) for item in db.scalars(items_for(list_id))],
        members=members,
    )


@router.patch("/{list_id}", status_code=204)
def update(list_id: RowId, body: ChecklistInfo, db: Db, user: CurrentUser) -> None:
    checklist, _, _ = _access(db, user, list_id, edit=True)
    checklist.name = " ".join(body.name.splitlines())
    checklist.description = body.description.strip()
    checklist.updated_at = func.clock_timestamp()


@router.delete("/{list_id}", status_code=204)
def delete(list_id: RowId, db: Db, user: CurrentUser) -> None:
    checklist, _, _ = _access(db, user, list_id, manage=True)
    db.delete(checklist)


@router.post("/{list_id}/items", status_code=204)
def add_items(list_id: RowId, body: BulkIn, db: Db, user: CurrentUser) -> None:
    checklist, _, _ = _access(db, user, list_id, edit=True)
    items = parse_items(body.text, list_id)
    if not items:
        raise HTTPException(422, "Enter at least one checklist item.")
    count = db.scalar(
        select(func.count()).select_from(ChecklistItem).where(ChecklistItem.checklist_id == list_id)
    )
    if count + len(items) > MAX_ITEMS:
        raise HTTPException(422, f"A checklist can hold up to {MAX_ITEMS} items.")
    if any(len(item.title) > MAX_TITLE or len(item.note) > MAX_NOTE for item in items):
        raise HTTPException(
            422, f"Titles can have up to {MAX_TITLE} characters and notes {MAX_NOTE}."
        )
    db.add_all(items)
    checklist.updated_at = func.clock_timestamp()


@router.patch("/{list_id}/items/{item_id}", status_code=204)
def update_item(list_id: RowId, item_id: RowId, body: ItemPatch, db: Db, user: CurrentUser) -> None:
    checklist, _, _ = _access(db, user, list_id, edit=True)
    item = _item(db, list_id, item_id)
    if body.title is not None:
        item.title = " ".join(body.title.splitlines())
    if body.note is not None:
        item.note = " ".join(body.note.splitlines())
    if body.done is not None:
        item.done = body.done
    checklist.updated_at = func.clock_timestamp()


@router.delete("/{list_id}/items/{item_id}", status_code=204)
def delete_item(list_id: RowId, item_id: RowId, db: Db, user: CurrentUser) -> None:
    checklist, _, _ = _access(db, user, list_id, edit=True)
    db.delete(_item(db, list_id, item_id))
    checklist.updated_at = func.clock_timestamp()


@router.get("/{list_id}/export", response_class=PlainTextResponse)
def export(list_id: RowId, db: Db, user: CurrentUser) -> PlainTextResponse:
    checklist, _, _ = _access(db, user, list_id)
    return PlainTextResponse(
        export_tasks(checklist, list(db.scalars(items_for(list_id)))),
        headers={
            "Content-Disposition": f'attachment; filename="checklist-{list_id}.md"',
        },
    )


@router.put("/{list_id}/visibility", status_code=204)
def update_visibility(list_id: RowId, body: VisibilityIn, db: Db, user: CurrentUser) -> None:
    checklist, _, _ = _access(db, user, list_id, manage=True)
    checklist.visibility = body.visibility
    checklist.updated_at = func.clock_timestamp()


@router.put("/{list_id}/members", status_code=204)
def share(list_id: RowId, body: ShareIn, db: Db, user: CurrentUser) -> None:
    checklist, _, _ = _access(db, user, list_id, manage=True)
    member = db.scalar(
        select(User)
        .where(func.lower(User.username) == body.username.lower(), User.is_active)
        .with_for_update(key_share=True, read=True)
    )
    if member is None:
        raise HTTPException(404, "Active member not found.")
    if member.id == checklist.owner_id:
        raise HTTPException(422, "The owner already has access.")
    grant = db.get(ChecklistMember, (list_id, member.id))
    if grant is None:
        grant = ChecklistMember(checklist_id=list_id, user_id=member.id)
        db.add(grant)
    grant.can_edit = body.can_edit
    checklist.updated_at = func.clock_timestamp()


@router.delete("/{list_id}/members/{user_id}", status_code=204)
def unshare(list_id: RowId, user_id: RowId, db: Db, user: CurrentUser) -> None:
    checklist, _, _ = _access(db, user, list_id, manage=True)
    grant = db.get(ChecklistMember, (list_id, user_id))
    if grant is not None:
        db.delete(grant)
        checklist.updated_at = func.clock_timestamp()
