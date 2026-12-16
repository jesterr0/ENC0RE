"""Read API 1.1 (docs/reference/contracts/read-api.md): checklists and claims for members' tools.

Reading a checklist or checking a claim needs any personal API token. Changing
one needs a token created with write access (`write_scope_required` otherwise).
The routes call the browser API's own functions, so permissions, limits and
locking are the same as in the app; only the models and the error format are
this contract's. A token acts as its member and for them alone: another
member's claim is not found, and deleting or sharing a checklist stays in the
browser.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from enc0re.checklists import MAX_ITEMS, export_tasks, items_for, visible_lists
from enc0re.claiming import MAX_SEASON, cancel_claim, renew_claim
from enc0re.models import Checklist, ChecklistItem, Claim
from enc0re.web.deps import Db
from enc0re.web.routes import checklists as browser_lists
from enc0re.web.routes import claims as browser_claims
from enc0re.web.routes.checklists import (
    Description,
    ItemNote,
    ItemTitle,
    ListName,
    Visibility,
)
from enc0re.web.routes.read_api import (
    ClaimOut,
    MediaType,
    TokenUser,
    WriteUser,
    _error,
)

router = APIRouter(prefix="/api/v1", tags=["read api v1"])

RowId = browser_lists.RowId

_CODES = {
    403: "forbidden",
    404: "not_found",
    409: "conflict",
    422: "invalid",
}


@contextmanager
def _v1_errors() -> Iterator[None]:
    """Browser routes raise plain-text details; this contract's errors carry a code."""
    try:
        yield
    except HTTPException as e:
        if isinstance(e.detail, str):
            raise _error(e.status_code, _CODES.get(e.status_code, "error"), e.detail) from None
        raise


# ---------------------------------------------------------------- /lists


class ItemOut(BaseModel):
    id: int
    title: str
    note: str
    done: bool


class ListOut(BaseModel):
    id: int
    name: str
    description: str
    visibility: Visibility
    # None when the owner's account is gone.
    owner: str | None
    updated_at: datetime
    item_count: int
    done_count: int
    can_edit: bool
    can_manage: bool


class ListDetailOut(ListOut):
    items: list[ItemOut]


class ListIn(BaseModel):
    name: ListName
    description: Description = ""
    visibility: Visibility = "private"


class ListPatch(BaseModel):
    """Fields left out keep their value."""

    name: ListName | None = None
    description: Description | None = None


class NewItem(BaseModel):
    title: ItemTitle
    note: ItemNote = ""
    done: bool = False


class ItemsIn(BaseModel):
    items: list[NewItem] = Field(min_length=1, max_length=MAX_ITEMS)


class ItemPatch(BaseModel):
    """Fields left out keep their value."""

    title: ItemTitle | None = None
    note: ItemNote | None = None
    done: bool | None = None


def _list_out(db: Db, row: tuple, items: list[ChecklistItem]) -> ListDetailOut:
    checklist, owner, can_edit, can_manage = row[:4]
    return ListDetailOut(
        id=checklist.id,
        name=checklist.name,
        description=checklist.description,
        visibility=checklist.visibility,
        owner=owner,
        updated_at=checklist.updated_at,
        item_count=len(items),
        done_count=sum(i.done for i in items),
        can_edit=bool(can_edit),
        can_manage=bool(can_manage),
        items=[ItemOut(id=i.id, title=i.title, note=i.note, done=i.done) for i in items],
    )


def _detail(db: Db, user, list_id: int) -> ListDetailOut:
    """The list as the member sees it now (after any change in this request)."""
    row = db.execute(visible_lists(user).where(Checklist.id == list_id)).one()
    db.refresh(row[0])
    return _list_out(db, tuple(row), list(db.scalars(items_for(list_id))))


@router.get("/lists", response_model=list[ListOut])
def lists(db: Db, user: TokenUser) -> list[ListOut]:
    """The checklists the member can open (their own, shared with them, and the group's),
    most recently changed first."""
    rows = db.execute(
        visible_lists(user)
        .add_columns(
            browser_lists._count(),
            browser_lists._count(ChecklistItem.done.is_(True)),
        )
        .order_by(Checklist.updated_at.desc(), Checklist.id.desc())
    )
    return [
        ListOut(
            id=checklist.id,
            name=checklist.name,
            description=checklist.description,
            visibility=checklist.visibility,
            owner=owner,
            updated_at=checklist.updated_at,
            item_count=count,
            done_count=done,
            can_edit=bool(can_edit),
            can_manage=bool(can_manage),
        )
        for checklist, owner, can_edit, can_manage, count, done in rows
    ]


@router.post("/lists", response_model=ListDetailOut, status_code=201)
def create_list(body: ListIn, db: Db, user: WriteUser) -> ListDetailOut:
    with _v1_errors():
        created = browser_lists.create(browser_lists.ChecklistIn(**body.model_dump()), db, user)
    return _detail(db, user, created.id)


@router.get("/lists/{list_id}", response_model=ListDetailOut)
def get_list(list_id: RowId, db: Db, user: TokenUser) -> ListDetailOut:
    with _v1_errors():
        browser_lists._access(db, user, list_id)
    return _detail(db, user, list_id)


@router.patch("/lists/{list_id}", response_model=ListDetailOut)
def edit_list(list_id: RowId, body: ListPatch, db: Db, user: WriteUser) -> ListDetailOut:
    with _v1_errors():
        checklist, _, _ = browser_lists._access(db, user, list_id, edit=True)
        browser_lists.update(
            list_id,
            browser_lists.ChecklistInfo(
                name=body.name if body.name is not None else checklist.name,
                description=(
                    body.description if body.description is not None else checklist.description
                ),
            ),
            db,
            user,
        )
        db.flush()
    return _detail(db, user, list_id)


@router.post("/lists/{list_id}/items", response_model=list[ItemOut], status_code=201)
def add_items(list_id: RowId, body: ItemsIn, db: Db, user: WriteUser) -> list[ItemOut]:
    with _v1_errors():
        checklist, _, _ = browser_lists._access(db, user, list_id, edit=True)
        count = db.scalar(
            select(func.count())
            .select_from(ChecklistItem)
            .where(ChecklistItem.checklist_id == list_id)
        )
        if count + len(body.items) > MAX_ITEMS:
            raise HTTPException(422, f"A checklist can hold up to {MAX_ITEMS} items.")
        # One line each, like the app's own editing.
        new = [
            ChecklistItem(
                checklist_id=list_id,
                title=" ".join(i.title.splitlines()),
                note=" ".join(i.note.splitlines()),
                done=i.done,
            )
            for i in body.items
        ]
        db.add_all(new)
        checklist.updated_at = func.clock_timestamp()
        db.flush()
    return [ItemOut(id=i.id, title=i.title, note=i.note, done=i.done) for i in new]


@router.patch("/lists/{list_id}/items/{item_id}", response_model=ItemOut)
def edit_item(list_id: RowId, item_id: RowId, body: ItemPatch, db: Db, user: WriteUser) -> ItemOut:
    with _v1_errors():
        browser_lists.update_item(
            list_id,
            item_id,
            browser_lists.ItemPatch(**body.model_dump(exclude_unset=True)),
            db,
            user,
        )
        db.flush()
        item = browser_lists._item(db, list_id, item_id)
    db.refresh(item)
    return ItemOut(id=item.id, title=item.title, note=item.note, done=item.done)


@router.delete("/lists/{list_id}/items/{item_id}", status_code=204)
def delete_item(list_id: RowId, item_id: RowId, db: Db, user: WriteUser) -> None:
    with _v1_errors():
        browser_lists.delete_item(list_id, item_id, db, user)


@router.get("/lists/{list_id}/export", response_class=PlainTextResponse)
def export_list(list_id: RowId, db: Db, user: TokenUser) -> PlainTextResponse:
    """The list as a Markdown task list, the same file the app downloads."""
    with _v1_errors():
        checklist, _, _ = browser_lists._access(db, user, list_id)
    return PlainTextResponse(export_tasks(checklist, list(db.scalars(items_for(list_id)))))


# ---------------------------------------------------------------- /claims


class EligibilityOut(BaseModel):
    """What POST /claims would decide for this work, without claiming it."""

    title: str
    variant_label: str
    # The member holding an active claim on it, if any.
    owner: str | None
    active_claims: int
    claim_limit: int | None
    # None when the member can claim; otherwise the code POST /claims would return.
    blocked: str | None
    blocked_message: str | None
    # A release of this variant exists and the group's rule is "warn": send confirm.
    needs_confirmation: bool
    existing_release_rule: Literal["warn", "block"]
    # Seasons: the numbers TMDB lists, and whether this one is listed.
    listed_seasons: list[int] | None
    season_listed: bool
    # Set when the season isn't listed: send confirm_unlisted.
    unlisted_message: str | None


class ClaimIn(BaseModel):
    media_type: MediaType
    tmdb_id: int = Field(ge=1)
    season_number: int | None = Field(default=None, ge=0, le=MAX_SEASON)
    variant_key: str = Field(min_length=1, max_length=255)
    # Qualifier values by key, e.g. {"cut": "directors"}.
    qualifiers: dict[str, str | None] = Field(default_factory=dict, max_length=8)
    # Accept an existing release (rule "warn") or a season TMDB doesn't list.
    confirm: bool = False
    confirm_unlisted: bool = False
    notes: str | None = Field(default=None, max_length=browser_claims.MAX_NOTES)


class CancelIn(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


def _own_claim(db: Db, user, claim_id: int) -> None:
    """A token touches only its member's claims, even when the member is a manager."""
    found = db.scalar(select(Claim.member_id).where(Claim.id == claim_id))
    if found != user.id:
        raise _error(404, "not_found", "No such claim.")


def _claim_out(db: Db, claim: Claim, user) -> ClaimOut:
    return ClaimOut.model_validate(browser_claims.claim_out(db, claim, user).model_dump())


@router.get("/claims/check", response_model=EligibilityOut)
def check_claim(
    db: Db,
    user: TokenUser,
    media_type: MediaType,
    tmdb_id: Annotated[int, Query(ge=1)],
    variant_key: Annotated[str, Query(min_length=1, max_length=255)],
    season_number: Annotated[int | None, Query(ge=0, le=MAX_SEASON)] = None,
    qualifier: Annotated[list[str], Query(max_length=8)] = [],  # noqa: B006
) -> EligibilityOut:
    """Whether the member could claim this work now. `qualifier` repeats, `key=value` each."""
    found = browser_claims.check(
        db, user, media_type, tmdb_id, variant_key, season_number, qualifier
    )
    return EligibilityOut.model_validate(found.model_dump())


@router.post("/claims", response_model=ClaimOut, status_code=201, response_model_exclude_unset=True)
def create_claim(body: ClaimIn, db: Db, user: WriteUser) -> ClaimOut:
    created = browser_claims.claim(browser_claims.ClaimIn(**body.model_dump()), db, user)
    return ClaimOut.model_validate(created.model_dump())


@router.post(
    "/claims/{claim_id}/cancel", response_model=ClaimOut, response_model_exclude_unset=True
)
def cancel(
    claim_id: Annotated[int, Path(ge=1, le=2**63 - 1)], body: CancelIn, db: Db, user: WriteUser
) -> ClaimOut:
    _own_claim(db, user, claim_id)
    canceled = cancel_claim(db, claim_id, user, body.reason)
    db.flush()
    return _claim_out(db, canceled, user)


@router.post("/claims/{claim_id}/renew", response_model=ClaimOut, response_model_exclude_unset=True)
def renew(claim_id: Annotated[int, Path(ge=1, le=2**63 - 1)], db: Db, user: WriteUser) -> ClaimOut:
    _own_claim(db, user, claim_id)
    renewed = renew_claim(db, claim_id, user)
    db.flush()
    return _claim_out(db, renewed, user)
