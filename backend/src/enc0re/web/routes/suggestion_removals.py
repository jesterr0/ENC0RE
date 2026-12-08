"""Member requests and staff decisions about group-wide suggestion removal."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from enc0re.inbox import send_notice
from enc0re.models import CatalogTitle, SuggestionRemovalRequest, User
from enc0re.web.deps import CurrentUser, Db, Manager

router = APIRouter(prefix="/suggestions/removals", tags=["suggestions"])


class RemovalIn(BaseModel):
    tmdb_id: int = Field(ge=1, le=2**63 - 1)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class DecisionIn(BaseModel):
    decision: Literal["approved", "dismissed"]


class RemovalOut(BaseModel):
    id: int
    tmdb_id: int
    title: str
    reason: str
    requested_by: str | None
    created_at: datetime
    reviewed_at: datetime | None


class RemovalPage(BaseModel):
    total: int
    items: list[RemovalOut]


@router.post("", status_code=status.HTTP_204_NO_CONTENT)
def request_removal(body: RemovalIn, db: Db, user: CurrentUser) -> None:
    movie = db.get(CatalogTitle, ("movie", body.tmdb_id))
    if movie is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Movie not found.")
    request_id = db.scalar(
        insert(SuggestionRemovalRequest)
        .values(
            tmdb_id=body.tmdb_id,
            title=movie.title or f"TMDb {body.tmdb_id}",
            reason=body.reason,
            requested_by_id=user.id,
        )
        .on_conflict_do_nothing()
        .returning(SuggestionRemovalRequest.id)
    )
    if request_id is None:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This movie is already awaiting review or has been removed from Suggestions.",
        )
    db.commit()


@router.get("", response_model=RemovalPage)
def list_removals(
    db: Db,
    _staff: Manager,
    view: Literal["pending", "removed"] = "pending",
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=25, ge=1, le=100),
) -> RemovalPage:
    removal = SuggestionRemovalRequest
    if view == "pending":
        filters = (removal.decision.is_(None),)
        order = (removal.created_at, removal.id)
    else:
        filters = (removal.decision == "approved", removal.restored_at.is_(None))
        order = (removal.reviewed_at.desc(), removal.id.desc())
    total = db.scalar(select(func.count()).select_from(removal).where(*filters))
    rows = db.execute(
        select(
            removal.id,
            removal.tmdb_id,
            removal.title,
            removal.reason,
            User.username.label("requested_by"),
            removal.created_at,
            removal.reviewed_at,
        )
        .outerjoin(User, User.id == removal.requested_by_id)
        .where(*filters)
        .order_by(*order)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).mappings()
    return RemovalPage(total=total or 0, items=[RemovalOut.model_validate(row) for row in rows])


@router.put("/{request_id}/decision", status_code=status.HTTP_204_NO_CONTENT)
def decide(request_id: int, body: DecisionIn, db: Db, staff: Manager) -> None:
    removal = db.scalar(
        update(SuggestionRemovalRequest)
        .where(
            SuggestionRemovalRequest.id == request_id, SuggestionRemovalRequest.decision.is_(None)
        )
        .values(decision=body.decision, reviewed_at=func.now(), reviewed_by_id=staff.id)
        .returning(SuggestionRemovalRequest)
    )
    if removal is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This request is no longer pending.")
    if removal.requested_by_id is not None:
        message = (
            f"{removal.title} was removed from Suggestions for the group."
            if body.decision == "approved"
            else f"Staff dismissed your request to remove {removal.title} from Suggestions."
        )
        send_notice(
            db,
            removal.requested_by_id,
            kind="suggestions.removal_decision",
            title=f"Suggestion removal request {body.decision}",
            message=message,
        )
    db.commit()


@router.put("/{request_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
def restore(request_id: int, db: Db, staff: Manager) -> None:
    restored = db.scalar(
        update(SuggestionRemovalRequest)
        .where(
            SuggestionRemovalRequest.id == request_id,
            SuggestionRemovalRequest.decision == "approved",
            SuggestionRemovalRequest.restored_at.is_(None),
        )
        .values(restored_at=func.now(), restored_by_id=staff.id)
        .returning(SuggestionRemovalRequest.id)
    )
    if restored is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This movie is no longer removed.")
    db.commit()
