"""The signed-in member's private inbox and its navigation counts."""

from datetime import datetime

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select, update

from enc0re.models import InboxNotice, SuggestionRemovalRequest
from enc0re.web.deps import CurrentUser, Db

router = APIRouter(prefix="/inbox", tags=["inbox"])


class NoticeOut(BaseModel):
    id: int
    kind: str
    title: str
    message: str
    created_at: datetime
    read_at: datetime | None


class InboxOut(BaseModel):
    total: int
    items: list[NoticeOut]


class InboxCountsOut(BaseModel):
    unread: int
    pending_removals: int


@router.get("", response_model=InboxOut)
def list_notices(
    db: Db,
    user: CurrentUser,
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=25, ge=1, le=100),
) -> InboxOut:
    owned = InboxNotice.recipient_id == user.id
    total = db.scalar(select(func.count()).select_from(InboxNotice).where(owned))
    rows = db.scalars(
        select(InboxNotice)
        .where(owned)
        .order_by(InboxNotice.created_at.desc(), InboxNotice.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return InboxOut(
        total=total or 0,
        items=[NoticeOut.model_validate(row, from_attributes=True) for row in rows],
    )


@router.get("/counts", response_model=InboxCountsOut)
def counts(db: Db, user: CurrentUser) -> InboxCountsOut:
    unread = db.scalar(
        select(func.count())
        .select_from(InboxNotice)
        .where(InboxNotice.recipient_id == user.id, InboxNotice.read_at.is_(None))
    )
    pending = 0
    if user.is_staff:
        pending = db.scalar(
            select(func.count())
            .select_from(SuggestionRemovalRequest)
            .where(SuggestionRemovalRequest.decision.is_(None))
        )
    return InboxCountsOut(unread=unread or 0, pending_removals=pending or 0)


@router.put("/{notice_id}/read", response_model=NoticeOut)
def mark_read(notice_id: int, db: Db, user: CurrentUser) -> NoticeOut:
    notice = db.scalar(
        update(InboxNotice)
        .where(InboxNotice.id == notice_id, InboxNotice.recipient_id == user.id)
        .values(read_at=func.coalesce(InboxNotice.read_at, func.now()))
        .returning(InboxNotice)
    )
    if notice is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notice not found.")
    db.commit()
    return NoticeOut.model_validate(notice, from_attributes=True)
