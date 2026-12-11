"""Manager API for release sources: register an adapter, rotate its token, set its mode."""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from enc0re import activity
from enc0re.ingest import new_token
from enc0re.models import ReleaseSource, Sighting
from enc0re.web.deps import Admin, CurrentSession, Db, Manager, lock_live_session, require_admin

router = APIRouter(tags=["sources"])

Mode = Literal["trusted", "review", "observe"]


class SourceOut(BaseModel):
    id: int
    name: str
    label: str
    mode: Mode
    # mode == "trusted", kept for clients written before modes.
    trusted: bool
    enabled: bool
    created_at: datetime
    last_batch_at: datetime | None
    last_batch_size: int | None
    checkpoint: str | None
    sightings: int = 0
    pending: int = 0
    unresolved: int = 0
    ignored: int = 0


class SourceCreated(SourceOut):
    # Shown once; only its hash is stored.
    token: str


class SourceCreate(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")
    label: str = Field(min_length=1, max_length=80)
    mode: Mode = "review"


class SourcePatch(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=80)
    mode: Mode | None = None
    enabled: bool | None = None


def _out(db, source: ReleaseSource) -> SourceOut:
    counts = dict(
        db.execute(
            select(Sighting.match_status, func.count())
            .where(Sighting.source_id == source.id)
            .group_by(Sighting.match_status)
        ).all()
    )
    return SourceOut(
        id=source.id,
        name=source.name,
        label=source.label,
        mode=source.mode,
        trusted=source.trusted,
        enabled=source.enabled,
        created_at=source.created_at,
        last_batch_at=source.last_batch_at,
        last_batch_size=source.last_batch_size,
        checkpoint=source.checkpoint,
        sightings=sum(counts.values()),
        pending=counts.get("pending", 0),
        unresolved=counts.get("unresolved", 0),
        ignored=counts.get("ignored", 0),
    )


def _get(db, source_id: int) -> ReleaseSource:
    source = db.get(ReleaseSource, source_id)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such source.")
    return source


@router.get("/sources", response_model=list[SourceOut])
def list_sources(db: Db, _manager: Manager) -> list[SourceOut]:
    return [_out(db, s) for s in db.scalars(select(ReleaseSource).order_by(ReleaseSource.name))]


@router.post("/sources", response_model=SourceCreated, status_code=201)
def create_source(
    body: SourceCreate, db: Db, manager: Admin, request: Request, session: CurrentSession
) -> SourceCreated:
    lock_live_session(request, db, manager, session)
    require_admin(manager)
    token, token_hash = new_token()
    source = ReleaseSource(
        name=body.name,
        label=body.label.strip(),
        mode=body.mode,
        token_hash=token_hash,
        created_by_id=manager.id,
    )
    try:
        with db.begin_nested():
            db.add(source)
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "A source with that name exists.") from None
    activity.record(
        db, manager, "source.created", ("source", source.id, source.name), mode=source.mode
    )
    db.commit()
    return SourceCreated(**_out(db, source).model_dump(), token=token)


@router.patch("/sources/{source_id}", response_model=SourceOut)
def update_source(
    source_id: int,
    body: SourcePatch,
    db: Db,
    manager: Admin,
    request: Request,
    session: CurrentSession,
) -> SourceOut:
    lock_live_session(request, db, manager, session)
    require_admin(manager)
    source = _get(db, source_id)
    was = source.mode
    before = {f: getattr(source, f) for f in ("label", "mode", "enabled")}
    for field in ("label", "mode", "enabled"):
        value = getattr(body, field)
        if field in body.model_fields_set and value is not None:
            setattr(source, field, value.strip() if isinstance(value, str) else value)
    if was == "review" and source.mode != "review":
        # Its sightings waiting for confirmation no longer need it: they are
        # matched again under the new mode. Other sightings keep their outcome.
        db.execute(
            update(Sighting)
            .where(
                Sighting.source_id == source.id,
                Sighting.match_status == "unresolved",
                Sighting.match_reason == "untrusted_source",
            )
            .values(
                match_status="pending",
                match_reason=None,
                match_detail=None,
                attempts=0,
                next_attempt_at=None,
            )
        )
    diff = activity.changes(before, {f: getattr(source, f) for f in before})
    if diff:
        activity.record(
            db, manager, "source.edited", ("source", source.id, source.name), changes=diff
        )
    db.commit()
    return _out(db, source)


@router.post("/sources/{source_id}/rotate-token", response_model=SourceCreated)
def rotate_token(
    source_id: int, db: Db, manager: Admin, request: Request, session: CurrentSession
) -> SourceCreated:
    lock_live_session(request, db, manager, session)
    require_admin(manager)
    source = _get(db, source_id)
    token, source.token_hash = new_token()
    activity.record(db, manager, "source.token_rotated", ("source", source.id, source.name))
    db.commit()
    return SourceCreated(**_out(db, source).model_dump(), token=token)
