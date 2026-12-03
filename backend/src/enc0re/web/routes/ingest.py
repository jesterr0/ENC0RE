"""Release source HTTP API (docs/contracts/release-source.md).

Authenticated by a per-source bearer token, never by a cookie, so these routes
sit outside the CSRF-protected /api router.
"""

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from enc0re.ingest import (
    MAX_BODY_BYTES,
    SUPPORTED_CONTRACTS,
    IngestError,
    IngestResult,
    find_source,
    submit,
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


class SourceInfo(BaseModel):
    name: str
    label: str
    # Contract 1.1: trusted, review or observe. `trusted` is mode == "trusted".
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


async def json_body(request: Request) -> object:
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY_BYTES:
            raise IngestError(
                413, "batch_too_large", f"The body must be at most {MAX_BODY_BYTES // 1024} KB."
            )
        chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks))
    except ValueError:
        raise IngestError(422, "invalid_batch", "The body is not JSON.", errors=[]) from None


@router.post("/sightings", response_model=IngestResult)
def post_sightings(db: Db, source: Source, payload: object = Depends(json_body)) -> IngestResult:
    result = submit(db, source, payload)
    db.commit()
    return result
