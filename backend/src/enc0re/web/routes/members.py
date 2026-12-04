"""Manager-only membership: members, invites, and password-reset links."""

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from enc0re import activity
from enc0re.auth import totp
from enc0re.auth.links import (
    INVITE_MAX_DAYS,
    RESET_MAX_HOURS,
    issue_invite,
    issue_password_reset,
)
from enc0re.auth.sessions import end_all_sessions
from enc0re.auth.tokens import revoke_all_tokens
from enc0re.avatars import (
    MAX_AVATAR_BYTES,
    AvatarRejected,
    avatar_url,
    remove_avatar,
    store_avatar,
)
from enc0re.labels import assignments
from enc0re.models import AccessLink, ApiToken, Claim, User
from enc0re.web.deps import CurrentUser, Db, Manager

router = APIRouter(tags=["members"])

Role = Literal["manager", "member"]


class AssignmentOut(BaseModel):
    """One of a member's labels, with who added it and when (managers)."""

    label_id: int
    assigned_by: str | None
    assigned_at: datetime


class MemberOut(BaseModel):
    id: int
    username: str
    role: Role
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None
    active_claims: int
    avatar_url: str | None
    # Personal API tokens (Members -> a member's tokens lists them).
    api_tokens: int = 0
    # Member labels in display order (docs/scope/member-labels.md).
    labels: list[AssignmentOut] = []
    # Two-factor login: on, and whether the group requires it of this member.
    two_factor_enabled: bool = False
    two_factor_required: bool = False


class MemberPatch(BaseModel):
    role: Role | None = None
    is_active: bool | None = None


class InviteIn(BaseModel):
    role: Role = "member"
    days: int = Field(default=7, ge=1, le=INVITE_MAX_DAYS)
    note: str | None = Field(default=None, max_length=200)


class InviteOut(BaseModel):
    id: int
    role: Role
    note: str | None
    status: Literal["pending", "used", "revoked", "expired"]
    created_at: datetime
    expires_at: datetime
    created_by: str | None
    used_by: str | None


class IssuedLinkOut(BaseModel):
    """Returned once, at creation. The path holds the only copy of the token."""

    id: int
    path: str
    expires_at: datetime


class ResetIn(BaseModel):
    hours: int = Field(default=24, ge=1, le=RESET_MAX_HOURS)


# ---------------------------------------------------------------- members


@router.get("/members", response_model=list[MemberOut])
def list_members(db: Db, _manager: Manager) -> list[MemberOut]:
    active_claims = (
        select(func.count())
        .where(Claim.member_id == User.id, Claim.state == "active")
        .correlate(User)
        .scalar_subquery()
    )
    api_tokens = (
        select(func.count()).where(ApiToken.user_id == User.id).correlate(User).scalar_subquery()
    )
    rows = db.execute(
        select(User, active_claims, api_tokens).order_by(func.lower(User.username))
    ).all()
    labels = assignments(db)
    level = totp.required_level(db)
    return [
        MemberOut(
            id=u.id,
            username=u.username,
            role=u.role,
            is_active=u.is_active,
            created_at=u.created_at,
            last_login_at=u.last_login_at,
            active_claims=n,
            avatar_url=avatar_url(u),
            api_tokens=t,
            labels=[AssignmentOut(**vars(a)) for a in labels.get(u.id, [])],
            two_factor_enabled=u.two_factor_enabled,
            two_factor_required=totp.required_for(u, level),
        )
        for u, n, t in rows
    ]


def _other_active_managers(db: Db, user_id: int) -> int:
    return db.scalar(
        select(func.count()).where(
            User.role == "manager", User.is_active.is_(True), User.id != user_id
        )
    )


@router.patch("/members/{user_id}", response_model=MemberOut)
def update_member(user_id: int, body: MemberPatch, db: Db, manager: Manager) -> MemberOut:
    # Lock managers so two concurrent demotions cannot both pass the last-manager check.
    db.execute(select(User.id).where(User.role == "manager").with_for_update())
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")

    loses_manager = (
        user.role == "manager"
        and user.is_active
        and (body.role == "member" or body.is_active is False)
    )
    if loses_manager and _other_active_managers(db, user.id) == 0:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The group must keep at least one active manager."
        )

    target = activity.member_target(user)
    if body.role is not None and body.role != user.role:
        activity.record(
            db, manager, "member.role_changed", target, changes={"role": [user.role, body.role]}
        )
        user.role = body.role
    if body.is_active is not None and body.is_active != user.is_active:
        action = "member.reactivated" if body.is_active else "member.deactivated"
        activity.record(db, manager, action, target)
    if body.is_active is not None:
        user.is_active = body.is_active
        if not body.is_active:
            end_all_sessions(db, user.id)
            revoke_all_tokens(db, user.id)
    db.commit()
    return next(m for m in list_members(db, manager) if m.id == user.id)


@router.delete("/members/{user_id}/avatar", response_model=MemberOut)
def delete_member_avatar(user_id: int, db: Db, manager: Manager) -> MemberOut:
    """Managers can remove any member's avatar (for example an unsuitable one)."""
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    remove_avatar(db, user)
    activity.record(db, manager, "member.avatar_removed", activity.member_target(user))
    db.commit()
    return next(m for m in list_members(db, manager) if m.id == user.id)


# ---------------------------------------------------------------- own avatar


class AvatarOut(BaseModel):
    avatar_url: str | None


async def _avatar_body(request: Request) -> bytes:
    """Read the raw body, stopping as soon as it exceeds the size limit."""
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_AVATAR_BYTES:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"An avatar must be at most {MAX_AVATAR_BYTES // 1024 // 1024} MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.get("/avatars", response_model=dict[str, str])
def member_avatars(db: Db, _user: CurrentUser) -> dict[str, str]:
    """Username → avatar URL for every member who has one, for showing avatars next
    to names anywhere (claim owners, history). Any signed-in member; groups are small,
    so the client fetches this once rather than every list carrying URLs."""
    rows = db.execute(select(User.username, User.avatar).where(User.avatar.is_not(None))).all()
    return {name: f"/media/{avatar}" for name, avatar in rows}


@router.put("/account/avatar", response_model=AvatarOut)
async def upload_avatar(request: Request, db: Db, user: CurrentUser) -> AvatarOut:
    """Body: the image bytes. The type is detected from the bytes, not the headers."""
    data = await _avatar_body(request)
    try:
        store_avatar(db, user, data)
    except AvatarRejected as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    db.commit()
    return AvatarOut(avatar_url=avatar_url(user))


@router.delete("/account/avatar", response_model=AvatarOut)
def delete_avatar(db: Db, user: CurrentUser) -> AvatarOut:
    remove_avatar(db, user)
    db.commit()
    return AvatarOut(avatar_url=None)


@router.post(
    "/members/{user_id}/password-reset",
    response_model=IssuedLinkOut,
    status_code=status.HTTP_201_CREATED,
)
def create_password_reset(user_id: int, body: ResetIn, db: Db, manager: Manager) -> IssuedLinkOut:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    if not user.is_active:
        raise HTTPException(status.HTTP_409_CONFLICT, "Reactivate the member first.")
    issued = issue_password_reset(db, user=user, hours=body.hours, created_by=manager)
    activity.record(
        db, manager, "member.reset_link", activity.member_target(user), hours=body.hours
    )
    db.commit()
    return IssuedLinkOut(
        id=issued.link.id, path=f"/reset/{issued.token}", expires_at=issued.link.expires_at
    )


# ---------------------------------------------------------------- invites


@router.get("/invites", response_model=list[InviteOut])
def list_invites(db: Db, _manager: Manager) -> list[InviteOut]:
    creator, redeemer = aliased(User), aliased(User)
    rows = db.execute(
        select(AccessLink, creator.username, redeemer.username)
        .outerjoin(creator, creator.id == AccessLink.created_by_id)
        .outerjoin(redeemer, redeemer.id == AccessLink.used_by_id)
        .where(AccessLink.kind == "invite")
        .order_by(AccessLink.created_at.desc())
        .limit(200)
    ).all()
    now = datetime.now(UTC)
    return [
        InviteOut(
            id=link.id,
            role=link.role,
            note=link.note,
            status=link.status(now),
            created_at=link.created_at,
            expires_at=link.expires_at,
            created_by=created_by,
            used_by=used_by,
        )
        for link, created_by, used_by in rows
    ]


@router.post("/invites", response_model=IssuedLinkOut, status_code=status.HTTP_201_CREATED)
def create_invite(body: InviteIn, db: Db, manager: Manager) -> IssuedLinkOut:
    note = body.note.strip() if body.note else None
    issued = issue_invite(db, role=body.role, days=body.days, created_by=manager, note=note or None)
    db.flush()
    activity.record(
        db,
        manager,
        "member.invited",
        ("invite", issued.link.id, note or f"#{issued.link.id}"),
        role=body.role,
        days=body.days,
    )
    db.commit()
    return IssuedLinkOut(
        id=issued.link.id, path=f"/join/{issued.token}", expires_at=issued.link.expires_at
    )


@router.post("/invites/{invite_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invite(invite_id: int, db: Db, manager: Manager) -> None:
    link = db.get(AccessLink, invite_id)
    if link is None or link.kind != "invite":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found.")
    if link.used_at is None and link.revoked_at is None:
        link.revoked_at = datetime.now(UTC)
        activity.record(
            db, manager, "member.invite_revoked", ("invite", link.id, link.note or f"#{link.id}")
        )
        db.commit()
