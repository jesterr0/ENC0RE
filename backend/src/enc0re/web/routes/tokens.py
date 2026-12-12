"""Personal API tokens: members manage their own, managers see and revoke members'.

These are browser routes (cookie and CSRF). The tokens themselves are only
accepted by the read API under /api/v1 (web/routes/read_api.py).
"""

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from enc0re import activity
from enc0re.auth.tokens import (
    MAX_PER_MEMBER,
    TooManyTokens,
    create_token,
    list_tokens,
    revoke_token,
)
from enc0re.models import ApiToken, User
from enc0re.web.deps import Admin, CurrentSession, CurrentUser, Db, lock_live_session, require_admin

router = APIRouter(tags=["api tokens"])


class TokenOut(BaseModel):
    id: int
    name: str
    scope: Literal["read", "write"]
    created_at: datetime
    last_used_at: datetime | None


class TokenIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    scope: Literal["read", "write"] = "read"


class TokenCreatedOut(TokenOut):
    """Returned once, at creation: `token` is the only copy."""

    token: str


def _out(row: ApiToken) -> TokenOut:
    return TokenOut(
        id=row.id,
        name=row.name,
        scope=row.scope,
        created_at=row.created_at,
        last_used_at=row.last_used_at,
    )


@router.get("/account/tokens", response_model=list[TokenOut])
def my_tokens(db: Db, user: CurrentUser) -> list[TokenOut]:
    return [_out(t) for t in list_tokens(db, user.id)]


@router.post("/account/tokens", response_model=TokenCreatedOut, status_code=201)
def new_token(
    body: TokenIn, db: Db, user: CurrentUser, request: Request, session: CurrentSession
) -> TokenCreatedOut:
    lock_live_session(request, db, user, session)
    name = body.name.strip()
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Give the token a name.")
    try:
        token, row = create_token(db, user, name, body.scope)
    except TooManyTokens:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"You can have up to {MAX_PER_MEMBER} tokens. Revoke one first.",
        ) from None
    db.commit()
    return TokenCreatedOut(**_out(row).model_dump(), token=token)


@router.delete("/account/tokens/{token_id}", status_code=204)
def delete_my_token(token_id: int, db: Db, user: CurrentUser) -> None:
    if not revoke_token(db, user.id, token_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such token.")


@router.get("/members/{user_id}/tokens", response_model=list[TokenOut])
def member_tokens(user_id: int, db: Db, _manager: Admin) -> list[TokenOut]:
    """A member's tokens, names and dates only (managers)."""
    if db.get(User, user_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    return [_out(t) for t in list_tokens(db, user_id)]


@router.delete("/members/{user_id}/tokens/{token_id}", status_code=204)
def delete_member_token(
    user_id: int, token_id: int, db: Db, manager: Admin, request: Request, session: CurrentSession
) -> None:
    lock_live_session(request, db, manager, session)
    require_admin(manager)
    token = db.get(ApiToken, token_id)
    name = token.name if token is not None else None
    if not revoke_token(db, user_id, token_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such token.")
    user = db.get(User, user_id)
    if user is not None:
        activity.record(
            db, manager, "member.token_revoked", activity.member_target(user), token=name
        )
