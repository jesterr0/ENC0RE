"""Release source HTTP API (docs/reference/contracts/release-source.md).

Authenticated by a per-source bearer token, never by a cookie, so these routes
sit outside the CSRF-protected /api router.
"""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select

from enc0re import logs, ops
from enc0re.ingest import (
    MAX_BODY_BYTES,
    MAX_ITEMS_PAGE,
    SUPPORTED_CONTRACTS,
    IngestError,
    IngestResult,
    ItemsPage,
    RequestResult,
    WithdrawalResult,
    find_source,
    live_items,
    live_request_items,
    submit,
    submit_requests,
    withdraw,
    withdraw_requests,
)
from enc0re.models import ReleaseSource
from enc0re.web.deps import Db

router = APIRouter(prefix="/api/ingest/v1", tags=["ingest"])


def require_source(request: Request, db: Db) -> ReleaseSource:
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    source = find_source(db, token.strip()) if scheme.lower() == "bearer" else None
    if source is None:
        raise IngestError(401, "bad_token", "Missing or unknown source token.")
    return source


Source = Annotated[ReleaseSource, Depends(require_source)]


def lock_source_for_write(db: Db, source: ReleaseSource) -> ReleaseSource:
    """Revalidate the authorized token under the lock held through the write."""
    current = db.scalar(
        select(ReleaseSource)
        .where(ReleaseSource.id == source.id, ReleaseSource.token_hash == source.token_hash)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if current is None:
        raise IngestError(401, "bad_token", "Missing or unknown source token.")
    return current


class SourceInfo(BaseModel):
    name: str
    label: str
    # trusted, review or observe. `trusted` is mode == "trusted".
    mode: str
    trusted: bool
    enabled: bool
    checkpoint: str | None
    contracts: list[str]


@router.get("/source", response_model=SourceInfo)
def who_am_i(source: Source) -> SourceInfo:
    return SourceInfo(
        name=source.name,
        label=source.label,
        mode=source.mode,
        trusted=source.trusted,
        enabled=source.enabled,
        checkpoint=source.checkpoint,
        contracts=list(SUPPORTED_CONTRACTS),
    )


async def json_body(request: Request, limit: int = MAX_BODY_BYTES) -> object:
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise IngestError(
                413, "batch_too_large", f"The body must be at most {limit // 1024} KB."
            )
        chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks))
    except ValueError:
        raise IngestError(422, "invalid_batch", "The body is not JSON.", errors=[]) from None


@router.post("/sightings", response_model=IngestResult)
def post_sightings(db: Db, source: Source, payload: object = Depends(json_body)) -> IngestResult:
    result = submit(db, lock_source_for_write(db, source), payload)
    db.commit()
    return result


@router.post("/withdrawals", response_model=WithdrawalResult)
def post_withdrawals(
    db: Db, source: Source, payload: object = Depends(json_body)
) -> WithdrawalResult:
    """Contract 1.3: the source's tracker no longer has these items."""
    result = withdraw(db, lock_source_for_write(db, source), payload)
    db.commit()
    return result


@router.get("/items", response_model=ItemsPage)
def get_items(
    db: Db,
    source: Source,
    cursor: str | None = None,
    limit: int = MAX_ITEMS_PAGE,
) -> ItemsPage:
    """Contract 1.3: the source's live item IDs, a page at a time, for diffing.

    `limit` is clamped to 1..5,000; a bad cursor gets the contract's error shape.
    """
    return live_items(db, source, cursor, limit)


@router.post("/requests", response_model=RequestResult)
def post_requests(db: Db, source: Source, payload: object = Depends(json_body)) -> RequestResult:
    """The tracker's requests (docs/scope/request-sources.md)."""
    result = submit_requests(db, lock_source_for_write(db, source), payload)
    db.commit()
    return result


@router.post("/request-withdrawals", response_model=WithdrawalResult)
def post_request_withdrawals(
    db: Db, source: Source, payload: object = Depends(json_body)
) -> WithdrawalResult:
    """Contract 1.4: requests the tracker deleted or no longer aims at the group."""
    result = withdraw_requests(db, lock_source_for_write(db, source), payload)
    db.commit()
    return result


@router.get("/request-items", response_model=ItemsPage)
def get_request_items(
    db: Db,
    source: Source,
    cursor: str | None = None,
    limit: int = MAX_ITEMS_PAGE,
) -> ItemsPage:
    """The source's live request IDs, a page at a time, for diffing."""
    return live_request_items(db, source, cursor, limit)


class StatusAck(BaseModel):
    key: str
    state: str


@router.post("/status", response_model=StatusAck)
def post_status(db: Db, source: Source, payload: object = Depends(json_body)) -> StatusAck:
    """An extension reports one thing about its own health (extension-status contract)."""
    try:
        row = ops.record_status(db, lock_source_for_write(db, source), payload)
    except ops.StatusError as exc:
        raise IngestError(422, "invalid_status", str(exc), errors=[]) from None
    db.commit()
    return StatusAck(key=row.key, state=row.state)


class LogsAck(BaseModel):
    stored: int
    dropped: int


async def logs_body(request: Request) -> object:
    return await json_body(request, logs.MAX_INGEST_BYTES)


@router.post("/logs", response_model=LogsAck)
def post_logs(db: Db, source: Source, payload: object = Depends(logs_body)) -> LogsAck:
    """An extension sends its warnings and errors for Settings → Logs (log reports)."""
    try:
        stored, dropped = logs.record_ingested(db, lock_source_for_write(db, source), payload)
    except logs.LogsError as exc:
        raise IngestError(422, "invalid_logs", str(exc), errors=[]) from None
    db.commit()
    return LogsAck(stored=stored, dropped=dropped)
