"""Release source ingestion: docs/contracts/release-source.md.

`submit()` is the one entry point for sightings. The HTTP endpoint and
in-process adapters both call it. It only stores sightings; the worker matches
them later (enc0re.matching). `withdraw()` and `live_items()` (contract 1.3,
docs/scope/withdrawn-sightings.md) let a source mark items its tracker deleted
and list what it still has live.

Replay: a sighting is keyed by (source, source_item_id). One INSERT ... ON
CONFLICT DO UPDATE writes a batch; the update only fires when the content
differs, so a replayed batch leaves rows (and their match outcome) untouched.
A changed sighting is queued for matching again unless it already completed
a claim. A batch that includes a withdrawn item restores it (`updated`) and
queues it for matching like a changed one.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)
from sqlalchemy import case, func, select, text, update
from sqlalchemy.orm import Session

from enc0re.models import Claim, ClaimEvent, Release, ReleaseSource, Sighting
from enc0re.releases import counts as release_counts

SUPPORTED_CONTRACTS = ("1.0", "1.1", "1.2", "1.3")
# Withdrawals came with 1.3; a withdrawal in an older version is refused.
WITHDRAWAL_CONTRACTS = tuple(
    c for c in SUPPORTED_CONTRACTS if tuple(map(int, c.split("."))) >= (1, 3)
)
MAX_BATCH = 500
MAX_BODY_BYTES = 2 * 1024 * 1024
MAX_ITEMS_PAGE = 5000
# Refuse, without `force`, a withdrawal of this share of a source's live items
# or more (the 30% rule of docs/scope/withdrawn-sightings.md, decision 3).
MASS_WITHDRAWAL = (3, 10)

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]*$")


class IngestError(Exception):
    """Shares the shape of enc0re.claiming.ClaimError (status, code, message, extra)."""

    def __init__(self, status: int, code: str, message: str, **extra):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.extra = extra

    def detail(self) -> dict:
        return {"code": self.code, "message": self.message, **self.extra}


# ---------------------------------------------------------------- tokens


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> tuple[str, str]:
    """A fresh source token and its hash. Only the hash is stored."""
    token = "cs_" + secrets.token_urlsafe(32)
    return token, hash_token(token)


def find_source(db: Session, token: str | None) -> ReleaseSource | None:
    if not token:
        return None
    return db.scalar(select(ReleaseSource).where(ReleaseSource.token_hash == hash_token(token)))


# ---------------------------------------------------------------- contract models


def _slug(value: str) -> str:
    value = value.strip().lower()
    if not SLUG.match(value) or len(value) > 32:
        raise ValueError("must be a lowercase slug like '2160p' or 'hdr10plus'")
    return value


Slug = Annotated[str, AfterValidator(_slug)]
SlugOrList = Slug | Annotated[list[Slug], Field(min_length=1, max_length=8)]


def _timestamp_text(value: Any) -> Any:
    # The contract says an RFC 3339 string; pydantic would also take a number.
    if not isinstance(value, str):
        raise ValueError("must be an RFC 3339 timestamp string with an offset")
    return value


Timestamp = Annotated[AwareDatetime, BeforeValidator(_timestamp_text)]


class _Lenient(BaseModel):
    # Fields from a newer minor contract version are dropped, not rejected.
    model_config = ConfigDict(extra="ignore")


class TmdbId(_Lenient):
    media_type: Literal["movie", "tv"]
    id: int = Field(gt=0, strict=True)


class ExternalIds(_Lenient):
    tmdb: TmdbId | None = None
    imdb: str | None = Field(default=None, pattern=r"^tt\d{1,10}$")
    tvdb: int | None = Field(default=None, gt=0, strict=True)


class Evidence(_Lenient):
    group: str | None = Field(default=None, min_length=1, max_length=64)
    scope: Literal["movie", "season", "episode", "multi_season"] | None = None
    season: int | None = Field(default=None, ge=0, le=9999, strict=True)
    episode: int | None = Field(default=None, ge=0, le=99999, strict=True)
    resolution: SlugOrList | None = None
    dynamic_range: SlugOrList | None = None
    cut: SlugOrList | None = None
    extra: SlugOrList | None = None  # since 1.2
    attributes: dict[Slug, SlugOrList] | None = Field(default=None, max_length=16)


class SightingIn(_Lenient):
    source_item_id: str = Field(min_length=1, max_length=255)
    raw_name: str = Field(min_length=1, max_length=512)
    published_at: Timestamp
    url: str | None = Field(default=None, max_length=2048)
    external_ids: ExternalIds = Field(default_factory=ExternalIds)
    evidence: Evidence = Field(default_factory=Evidence)

    @field_validator("raw_name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("url")
    @classmethod
    def _url(cls, v: str | None) -> str | None:
        if v is not None and not re.match(r"^https?://\S+$", v):
            raise ValueError("must be an http or https URL")
        return v


class Batch(_Lenient):
    contract: str
    checkpoint: str | None = Field(default=None, max_length=1024)
    sightings: list[Any] = Field(min_length=1, max_length=MAX_BATCH)


class IngestResult(BaseModel):
    # The batch's own contract version: an adapter is answered in the version it speaks.
    contract: str
    accepted: int
    created: int
    updated: int
    unchanged: int
    checkpoint: str | None


# ---------------------------------------------------------------- validation


# Union branches show up in pydantic error locations ("str", "list[...]"); they
# mean nothing to an adapter author.
_TAGS = {"str", "int", "list", "dict"}


def _errors(exc: ValidationError, index: int | None = None) -> list[dict]:
    out: list[dict] = []
    seen = set()
    for e in exc.errors(include_url=False):
        loc = [str(p) for p in e["loc"] if str(p) not in _TAGS and "[" not in str(p)]
        if index is None and loc[:1] == ["sightings"] and len(loc) > 1:
            where = (int(loc[1]), ".".join(loc[2:]))
        else:
            where = (index, ".".join(loc))
        if where not in seen:
            seen.add(where)
            out.append({"index": where[0], "field": where[1], "message": e["msg"]})
    return out


def parse_batch(payload: Any) -> tuple[Batch, list[SightingIn]]:
    """Validate a whole batch. Raises IngestError listing every problem."""
    contract = payload.get("contract") if isinstance(payload, dict) else None
    if contract not in SUPPORTED_CONTRACTS:
        raise IngestError(
            422,
            "unsupported_contract",
            f"Contract {contract!r} is not supported.",
            supported=list(SUPPORTED_CONTRACTS),
        )
    try:
        batch = Batch.model_validate(payload)
    except ValidationError as exc:
        raise IngestError(
            422, "invalid_batch", "The batch is not valid.", errors=_errors(exc)
        ) from None

    items: list[SightingIn] = []
    errors: list[dict] = []
    seen: dict[str, int] = {}
    for i, raw in enumerate(batch.sightings):
        try:
            item = SightingIn.model_validate(raw)
        except ValidationError as exc:
            errors.extend(_errors(exc, i))
            continue
        if item.source_item_id in seen:
            errors.append(
                {
                    "index": i,
                    "field": "source_item_id",
                    "message": f"duplicates sighting {seen[item.source_item_id]} in this batch",
                }
            )
            continue
        seen[item.source_item_id] = i
        items.append(item)
    if errors:
        raise IngestError(422, "invalid_batch", "The batch is not valid.", errors=errors)
    return batch, items


# ---------------------------------------------------------------- storing


def _row(source_id: int, item: SightingIn) -> dict:
    return {
        "source_id": source_id,
        "source_item_id": item.source_item_id,
        "raw_name": item.raw_name,
        "published_at": item.published_at,
        "url": item.url,
        "evidence": item.evidence.model_dump(exclude_none=True, mode="json"),
        "external_ids": item.external_ids.model_dump(exclude_none=True, mode="json"),
    }


UPSERT = text(
    """
    INSERT INTO sighting AS s
        (source_id, source_item_id, raw_name, published_at, url, evidence, external_ids)
    SELECT source_id, source_item_id, raw_name, published_at, url, evidence, external_ids
    FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
        source_id bigint, source_item_id text, raw_name text, published_at timestamptz,
        url text, evidence jsonb, external_ids jsonb)
    ON CONFLICT (source_id, source_item_id) DO UPDATE SET
        raw_name = excluded.raw_name,
        published_at = excluded.published_at,
        url = excluded.url,
        evidence = excluded.evidence,
        external_ids = excluded.external_ids,
        updated_at = now(),
        -- A completion is never undone; anything else is matched again.
        match_status = CASE WHEN s.match_reason = 'completed'
            THEN s.match_status ELSE 'pending' END,
        match_reason = CASE WHEN s.match_reason = 'completed'
            THEN s.match_reason ELSE NULL END,
        attempts = 0,
        next_attempt_at = NULL,
        last_error = NULL,
        withdrawn_at = NULL
    WHERE (s.raw_name, s.published_at, s.url, s.evidence, s.external_ids)
        IS DISTINCT FROM
        (excluded.raw_name, excluded.published_at, excluded.url, excluded.evidence,
         excluded.external_ids)
        -- Sent again after a withdrawal: restored.
        OR s.withdrawn_at IS NOT NULL
    RETURNING (xmax = 0) AS inserted
    """
)


def submit(db: Session, source: ReleaseSource, payload: Any) -> IngestResult:
    """Validate and store one batch. The caller commits.

    Raises IngestError when the source is disabled or the batch is invalid;
    then nothing is stored.
    """
    if not source.enabled:
        raise IngestError(403, "source_disabled", "This source is disabled.")
    batch, items = parse_batch(payload)
    rows = json.dumps([_row(source.id, item) for item in items], default=_json_default)
    written = [r.inserted for r in db.execute(UPSERT, {"rows": rows})]
    created = sum(1 for w in written if w)
    updated = len(written) - created

    values: dict[str, Any] = {"last_batch_at": func.now(), "last_batch_size": len(items)}
    if batch.checkpoint is not None:
        values["checkpoint"] = batch.checkpoint
    db.execute(update(ReleaseSource).where(ReleaseSource.id == source.id).values(**values))
    db.flush()
    db.refresh(source)
    return IngestResult(
        contract=batch.contract,
        accepted=len(items),
        created=created,
        updated=updated,
        unchanged=len(items) - len(written),
        checkpoint=source.checkpoint,
    )


# ---------------------------------------------------------------- withdrawals (1.3)


SourceItemId = Annotated[str, Field(min_length=1, max_length=255, strict=True)]


class Withdrawal(_Lenient):
    contract: str
    source_item_ids: list[SourceItemId] = Field(min_length=1, max_length=MAX_BATCH)
    force: bool = Field(default=False, strict=True)


class WithdrawalResult(BaseModel):
    contract: str
    withdrawn: int
    unknown: int
    already_withdrawn: int


def parse_withdrawal(payload: Any) -> Withdrawal:
    contract = payload.get("contract") if isinstance(payload, dict) else None
    if contract not in WITHDRAWAL_CONTRACTS:
        raise IngestError(
            422,
            "unsupported_contract",
            f"Contract {contract!r} has no withdrawals.",
            supported=list(WITHDRAWAL_CONTRACTS),
        )
    try:
        return Withdrawal.model_validate(payload)
    except ValidationError as exc:
        raise IngestError(
            422, "invalid_batch", "The withdrawal is not valid.", errors=_errors(exc)
        ) from None


def live_count(db: Session, source_id: int) -> int:
    return db.scalar(
        select(func.count())
        .select_from(Sighting)
        .where(Sighting.source_id == source_id, Sighting.withdrawn_at.is_(None))
    )


# Leaves review and the matching queue; a matched one keeps its outcome.
_WAITING = ("pending", "unresolved")


def withdraw(db: Session, source: ReleaseSource, payload: Any) -> WithdrawalResult:
    """Mark items the source's tracker no longer has. The caller commits.

    Unknown and already-withdrawn IDs are counted, so a replay is safe. Raises
    IngestError when the source is disabled, the payload is invalid, or the call
    would withdraw 30% or more of the source's live items without `force`.
    """
    if not source.enabled:
        raise IngestError(403, "source_disabled", "This source is disabled.")
    body = parse_withdrawal(payload)
    ids = list(dict.fromkeys(body.source_item_ids))
    # One withdrawal per source at a time, so the guard counts what is there.
    db.execute(select(ReleaseSource.id).where(ReleaseSource.id == source.id).with_for_update())
    rows = db.execute(
        select(Sighting.id, Sighting.withdrawn_at, Sighting.release_id).where(
            Sighting.source_id == source.id, Sighting.source_item_id.in_(ids)
        )
    ).all()
    live = [r for r in rows if r.withdrawn_at is None]
    result = WithdrawalResult(
        contract=body.contract,
        withdrawn=len(live),
        unknown=len(ids) - len(rows),
        already_withdrawn=len(rows) - len(live),
    )
    if not live:
        return result
    total = live_count(db, source.id)
    share, of = MASS_WITHDRAWAL
    if not body.force and len(live) * of >= total * share:
        raise IngestError(
            409,
            "mass_withdrawal",
            f"This would withdraw {len(live)} of the source's {total} live items"
            f' ({share * 100 // of}% or more). Send "force": true if that is right.',
            live=total,
            requested=len(live),
        )

    waiting = Sighting.match_status.in_(_WAITING)
    db.execute(
        update(Sighting)
        .where(Sighting.id.in_([r.id for r in live]))
        .values(
            withdrawn_at=func.now(),
            updated_at=func.now(),
            match_reason=case((waiting, "withdrawn"), else_=Sighting.match_reason),
            match_detail=case((waiting, None), else_=Sighting.match_detail),
            claim_id=case((waiting, None), else_=Sighting.claim_id),
            match_status=case((waiting, "ignored"), else_=Sighting.match_status),
        )
        .execution_options(synchronize_session=False)
    )
    _note_withdrawn_completions(db, source, {r.release_id for r in live if r.release_id})
    db.flush()
    return result


def _note_withdrawn_completions(db: Session, source: ReleaseSource, release_ids: set[int]) -> None:
    """A completed claim whose release just stopped counting gets a history entry.

    The claim stays completed (decision 2); a manager can still act by hand.
    """
    if not release_ids:
        return
    gone = db.execute(
        select(Release.id, Release.name).where(Release.id.in_(release_ids), ~release_counts())
    ).all()
    if not gone:
        return
    names = dict(gone)
    for claim_id, release_id in db.execute(
        select(Claim.id, Claim.completed_release_id).where(
            Claim.state == "completed", Claim.completed_release_id.in_(names)
        )
    ):
        db.add(
            ClaimEvent(
                claim_id=claim_id,
                kind="withdrawn",
                reason=" ".join(
                    filter(None, ["Release", names[release_id], f"withdrawn from {source.label}."])
                ),
            )
        )


class ItemsPage(BaseModel):
    contract: str
    source_item_ids: list[str]
    next_cursor: str | None


def live_items(
    db: Session, source: ReleaseSource, cursor: str | None, limit: int = MAX_ITEMS_PAGE
) -> ItemsPage:
    """One page of the source's live `source_item_id`s, in a stable order.

    The cursor is opaque to the adapter (today: the last row's id).
    """
    after = 0
    if cursor:
        if not cursor.isdigit() or len(cursor) > 19:
            raise IngestError(422, "invalid_cursor", "The cursor is not one this core gave out.")
        after = int(cursor)
    limit = max(1, min(limit, MAX_ITEMS_PAGE))
    rows = db.execute(
        select(Sighting.id, Sighting.source_item_id)
        .where(
            Sighting.source_id == source.id,
            Sighting.withdrawn_at.is_(None),
            Sighting.id > after,
        )
        .order_by(Sighting.id)
        .limit(limit + 1)
    ).all()
    more = len(rows) > limit
    rows = rows[:limit]
    return ItemsPage(
        contract=WITHDRAWAL_CONTRACTS[-1],
        source_item_ids=[r.source_item_id for r in rows],
        next_cursor=str(rows[-1].id) if more else None,
    )


def _json_default(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"cannot serialise {type(value).__name__}")
