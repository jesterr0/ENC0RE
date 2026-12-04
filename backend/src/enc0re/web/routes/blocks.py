"""Blocked titles: managers block new claims on a title or one season
(docs/scope/blocked-titles.md). Everyone sees blocks on the title page, through
`GET /api/titles/{media_type}/{tmdb_id}/history`."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from enc0re import activity
from enc0re.blocks import BlockError, active_claims, list_blocks, remove_block, set_block
from enc0re.claiming import MAX_SEASON
from enc0re.models import TitleBlock
from enc0re.web.deps import Db, Manager

router = APIRouter(tags=["blocks"])


class BlockOut(BaseModel):
    id: int
    media_type: Literal["movie", "tv"]
    tmdb_id: int
    season_number: int | None
    reason: str
    blocked_at: datetime
    updated_at: datetime


class BlockRowOut(BlockOut):
    title: str | None
    blocked_by: str | None
    active_claims: int


class BlockPageOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[BlockRowOut]


class BlockIn(BaseModel):
    media_type: Literal["movie", "tv"]
    tmdb_id: int = Field(ge=1)
    season_number: int | None = Field(default=None, ge=0, le=MAX_SEASON)
    # Checked again after trimming (enc0re.blocks.MAX_REASON).
    reason: str = Field(max_length=2000)


class BlockSetOut(BaseModel):
    block: BlockOut
    # Active claims the block covers; they stay (decision 2).
    active_claims: int


def block_out(block: TitleBlock) -> BlockOut:
    return BlockOut.model_validate(block, from_attributes=True)


@router.get("/blocks", response_model=BlockPageOut)
def get_blocks(
    db: Db,
    _manager: Manager,
    page: int = Query(default=1, ge=1, le=100_000),
    page_size: int = Query(default=50, ge=1, le=100),
) -> BlockPageOut:
    total, rows = list_blocks(db, page, page_size)
    return BlockPageOut(
        total=total,
        page=page,
        page_size=page_size,
        items=[
            BlockRowOut(
                **block_out(r.block).model_dump(),
                title=r.title,
                blocked_by=r.blocked_by,
                active_claims=r.active_claims,
            )
            for r in rows
        ],
    )


@router.put("/blocks", response_model=BlockSetOut)
def put_block(body: BlockIn, db: Db, manager: Manager) -> BlockSetOut:
    """Block a title or season, or change the reason of its block."""
    old_reason = db.scalar(
        select(TitleBlock.reason).where(
            TitleBlock.media_type == body.media_type,
            TitleBlock.tmdb_id == body.tmdb_id,
            func.coalesce(TitleBlock.season_number, -1)
            == (-1 if body.season_number is None else body.season_number),
        )
    )
    try:
        block = set_block(
            db, manager, body.media_type, body.tmdb_id, body.season_number, body.reason
        )
    except BlockError as exc:
        raise HTTPException(exc.status, exc.message) from None
    target = activity.title_target(db, block.media_type, block.tmdb_id, block.season_number)
    if old_reason is None:
        activity.record(db, manager, "block.set", target, reason=block.reason)
    elif old_reason != block.reason:
        activity.record(
            db, manager, "block.edited", target, changes={"reason": [old_reason, block.reason]}
        )
    db.commit()
    return BlockSetOut(block=block_out(block), active_claims=active_claims(db, block))


@router.delete("/blocks/{block_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_block(block_id: int, db: Db, manager: Manager) -> None:
    block = db.get(TitleBlock, block_id)
    if block is not None:
        target = activity.title_target(db, block.media_type, block.tmdb_id, block.season_number)
        activity.record(db, manager, "block.removed", target, reason=block.reason)
    try:
        remove_block(db, block_id)
    except BlockError as exc:
        raise HTTPException(exc.status, exc.message) from None
    db.commit()
