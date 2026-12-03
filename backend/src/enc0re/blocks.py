"""Blocked titles (docs/scope/blocked-titles.md).

A manager blocks new claims on a title, or on one season of a series, with a
reason members see. A block stops new work only: active claims stay (and can
renew, extend and complete), and releases and sightings are recorded as usual.
`check_work()` refuses a blocked unit first; `browse()` leaves blocked units out
of "needs" (so out of Suggestions) and labels them in "all".

When a whole-title block and a season block both cover a season, the
whole-title block is the one shown (`covering()`).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import and_, func, or_, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from enc0re.models import CatalogTitle, Claim, TitleBlock, User

MAX_REASON = 500


class BlockError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def _covers(media_type: str, tmdb_id: int, season_number: int | None):
    """Blocks that cover this unit: the whole title, or this exact season."""
    own_season = (
        TitleBlock.season_number.is_(None)
        if season_number is None
        else or_(TitleBlock.season_number.is_(None), TitleBlock.season_number == season_number)
    )
    return and_(TitleBlock.media_type == media_type, TitleBlock.tmdb_id == tmdb_id, own_season)


def covering(
    db: Session, media_type: str, tmdb_id: int, season_number: int | None
) -> TitleBlock | None:
    """The block that stops a claim on this unit, whole-title block first."""
    return db.scalars(
        select(TitleBlock)
        .where(_covers(media_type, tmdb_id, season_number))
        .order_by(TitleBlock.season_number.nulls_first())
        .limit(1)
    ).first()


def for_title(db: Session, media_type: str, tmdb_id: int) -> list[TitleBlock]:
    """Every block on a title, whole-title block first, then by season."""
    return list(
        db.scalars(
            select(TitleBlock)
            .where(TitleBlock.media_type == media_type, TitleBlock.tmdb_id == tmdb_id)
            .order_by(TitleBlock.season_number.nulls_first())
        )
    )


def active_claims(db: Session, block: TitleBlock) -> int:
    """Active claims the block covers (they stay; managers cancel them by hand)."""
    season = true() if block.season_number is None else Claim.season_number == block.season_number
    return db.scalar(
        select(func.count())
        .select_from(Claim)
        .where(
            Claim.state == "active",
            Claim.media_type == block.media_type,
            Claim.tmdb_id == block.tmdb_id,
            season,
        )
    )


def clean_reason(reason: str) -> str:
    reason = reason.strip()
    if not reason:
        raise BlockError(422, "Give a reason.")
    if len(reason) > MAX_REASON:
        raise BlockError(422, f"Keep the reason under {MAX_REASON} characters.")
    return reason


def set_block(
    db: Session,
    actor: User,
    media_type: str,
    tmdb_id: int,
    season_number: int | None,
    reason: str,
) -> TitleBlock:
    """Create a block, or update the reason of the one already there."""
    from enc0re.claiming import MAX_SEASON  # claiming imports this module

    if media_type not in ("movie", "tv"):
        raise BlockError(422, "Unknown media type.")
    if season_number is not None and media_type == "movie":
        raise BlockError(422, "Movies have no season.")
    if season_number is not None and not 0 <= season_number <= MAX_SEASON:
        raise BlockError(422, f"Season numbers run from 0 to {MAX_SEASON}.")
    reason = clean_reason(reason)
    in_catalog = db.scalar(
        select(CatalogTitle.tmdb_id).where(
            CatalogTitle.media_type == media_type, CatalogTitle.tmdb_id == tmdb_id
        )
    )
    if in_catalog is None:
        raise BlockError(404, "That title is not in the catalog.")
    block_id = db.scalar(
        insert(TitleBlock)
        .values(
            media_type=media_type,
            tmdb_id=tmdb_id,
            season_number=season_number,
            reason=reason,
            blocked_by=actor.id,
        )
        .on_conflict_do_update(
            index_elements=[
                TitleBlock.media_type,
                TitleBlock.tmdb_id,
                func.coalesce(TitleBlock.season_number, -1),
            ],
            set_={"reason": reason, "updated_at": func.now()},
        )
        .returning(TitleBlock.id)
    )
    block = db.get(TitleBlock, block_id)
    db.refresh(block)
    return block


def remove_block(db: Session, block_id: int) -> None:
    block = db.get(TitleBlock, block_id)
    if block is None:
        raise BlockError(404, "No such block.")
    db.delete(block)


@dataclass
class BlockRow:
    block: TitleBlock
    title: str | None
    blocked_by: str | None
    active_claims: int


def list_blocks(db: Session, page: int, page_size: int) -> tuple[int, list[BlockRow]]:
    """Newest first, with the title, who blocked it and its active claims."""
    total = db.scalar(select(func.count()).select_from(TitleBlock))
    claims = (
        select(func.count())
        .select_from(Claim)
        .where(
            Claim.state == "active",
            Claim.media_type == TitleBlock.media_type,
            Claim.tmdb_id == TitleBlock.tmdb_id,
            or_(
                TitleBlock.season_number.is_(None),
                Claim.season_number == TitleBlock.season_number,
            ),
        )
        .correlate(TitleBlock)
        .scalar_subquery()
    )
    rows = db.execute(
        select(TitleBlock, CatalogTitle.title, User.username, claims)
        .outerjoin(
            CatalogTitle,
            (CatalogTitle.media_type == TitleBlock.media_type)
            & (CatalogTitle.tmdb_id == TitleBlock.tmdb_id),
        )
        .outerjoin(User, User.id == TitleBlock.blocked_by)
        .order_by(TitleBlock.blocked_at.desc(), TitleBlock.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return total, [BlockRow(b, title, by, count) for b, title, by, count in rows]
