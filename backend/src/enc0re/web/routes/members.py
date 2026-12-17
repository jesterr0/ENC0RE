"""Manager-only membership: members, invites, and password-reset links."""

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from enc0re import activity
from enc0re.auth import totp
from enc0re.auth.access import has_other_active_admin, set_member_access
from enc0re.auth.links import (
    INVITE_MAX_DAYS,
    RESET_MAX_HOURS,
    issue_invite,
    issue_password_reset,
)
from enc0re.avatars import (
    MAX_AVATAR_BYTES,
    AvatarRejected,
    avatar_url,
    reclaim_avatar,
    replace_avatar,
    store_avatar,
)
from enc0re.labels import assignments
from enc0re.models import AccessLink, ApiToken, Claim, User
from enc0re.models.users import EMAIL_PATTERN, USERNAME_PATTERN, InviteRole, Role
from enc0re.web.deps import (
    Admin,
    CurrentSession,
    CurrentUser,
    Db,
    Manager,
    lock_live_session,
    require_admin,
    require_manager,
)

router = APIRouter(tags=["members"])


class AssignmentOut(BaseModel):
    """One of a member's labels, with who added it and when (managers)."""

    label_id: int
    assigned_by: str | None
    assigned_at: datetime


class MemberOut(BaseModel):
    id: int
    username: str
    email: str | None = None
    role: Role
    is_active: bool
    created_at: datetime
    last_login_at: datetime | None
    last_seen_at: datetime | None
    active_claims: int
    avatar_url: str | None
    # Personal API tokens (Members -> a member's tokens lists them).
    api_tokens: int = 0
    # Member labels in display order (docs/scope/member-labels.md).
    labels: list[AssignmentOut] = []
    # Two-factor login: on, and whether the group requires it of this member.
    two_factor_enabled: bool = False
    two_factor_required: bool = False
    # Admins: when the member asked for a password reset from the sign-in page.
    reset_requested_at: datetime | None = None


class MemberPatch(BaseModel):
    username: str | None = Field(default=None, pattern=USERNAME_PATTERN)
    email: str | None = Field(default=None, max_length=254, pattern=EMAIL_PATTERN)
    role: Role | None = None
    is_active: bool | None = None


class InviteIn(BaseModel):
    role: InviteRole = "member"
    days: int = Field(default=7, ge=1, le=INVITE_MAX_DAYS)
    note: str | None = Field(default=None, max_length=200)


class InviteOut(BaseModel):
    id: int
    role: InviteRole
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


@router.get("/members", response_model=list[MemberOut], response_model_exclude_unset=True)
def list_members(db: Db, manager: Manager) -> list[MemberOut]:
    active_claims = (
        select(func.count())
        .where(Claim.member_id == User.id, Claim.state == "active")
        .correlate(User)
        .scalar_subquery()
    )
    api_tokens = (
        select(func.count()).where(ApiToken.user_id == User.id).correlate(User).scalar_subquery()
    )
    rows = db.execute(select(User, active_claims, api_tokens).order_by(func.lower(User.username)))
    labels = assignments(db)
    level = totp.required_level(db)
    return [
        MemberOut(
            id=u.id,
            username=u.username,
            **({"email": u.email} if manager.is_admin else {}),
            role=u.role,
            is_active=u.is_active,
            created_at=u.created_at,
            last_login_at=u.last_login_at,
            last_seen_at=u.last_seen_at,
            active_claims=n,
            avatar_url=avatar_url(u),
            api_tokens=t if manager.is_admin else 0,
            labels=[AssignmentOut(**vars(a)) for a in labels.get(u.id, [])],
            two_factor_enabled=u.two_factor_enabled,
            two_factor_required=totp.required_for(u, level),
            **({"reset_requested_at": u.reset_requested_at} if manager.is_admin else {}),
        )
        for u, n, t in rows
    ]


@router.patch("/members/{user_id}", response_model=MemberOut, response_model_exclude_unset=True)
def update_member(
    user_id: int,
    body: MemberPatch,
    db: Db,
    manager: Manager,
    request: Request,
    session: CurrentSession,
) -> MemberOut:
    lock_live_session(request, db, manager, session)
    require_manager(manager)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    edits_email = "email" in body.model_fields_set
    if body.role is not None or user.is_staff or body.username is not None or edits_email:
        require_admin(manager)
    role = body.role if body.role is not None else user.role
    active = body.is_active if body.is_active is not None else user.is_active
    if (
        user.is_admin
        and user.is_active
        and (role != "admin" or not active)
        and not (has_other_active_admin(db, user))
    ):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "The group must keep at least one active Admin."
        )

    target = activity.member_target(user)
    if body.username is not None and body.username != user.username:
        previous = user.username
        user.username = body.username
        try:
            db.flush()
        except IntegrityError:
            raise HTTPException(status.HTTP_409_CONFLICT, "That username is taken.") from None
        activity.record(
            db,
            manager,
            "member.username_changed",
            target,
            changes={"username": [previous, user.username]},
        )
    if edits_email and body.email != user.email:
        user.email = body.email
        activity.record(db, manager, "member.email_changed", target)
    if role != user.role:
        activity.record(
            db, manager, "member.role_changed", target, changes={"role": [user.role, role]}
        )
    if active != user.is_active:
        action = "member.reactivated" if active else "member.deactivated"
        activity.record(db, manager, action, target)
    if body.role is not None or body.is_active is not None:
        set_member_access(db, user, role=role, active=active)
    db.commit()
    return next(m for m in list_members(db, manager) if m.id == user.id)


@router.delete(
    "/members/{user_id}/avatar", response_model=MemberOut, response_model_exclude_unset=True
)
def delete_member_avatar(
    user_id: int, db: Db, manager: Manager, request: Request, session: CurrentSession
) -> MemberOut:
    lock_live_session(request, db, manager, session)
    require_manager(manager)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    if user.is_staff:
        require_admin(manager)
    previous = replace_avatar(user, None)
    activity.record(db, manager, "member.avatar_removed", activity.member_target(user))
    db.commit()
    reclaim_avatar(db, previous)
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
def upload_avatar(
    request: Request,
    db: Db,
    user: CurrentUser,
    session: CurrentSession,
    data: bytes = Depends(_avatar_body),
) -> AvatarOut:
    """Body: the image bytes. The type is detected from the bytes, not the headers."""
    lock_live_session(request, db, user, session)
    try:
        previous = store_avatar(user, data)
    except AvatarRejected as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    db.commit()
    reclaim_avatar(db, previous)
    return AvatarOut(avatar_url=avatar_url(user))


@router.delete("/account/avatar", response_model=AvatarOut)
def delete_avatar(
    request: Request, db: Db, user: CurrentUser, session: CurrentSession
) -> AvatarOut:
    lock_live_session(request, db, user, session)
    previous = replace_avatar(user, None)
    db.commit()
    reclaim_avatar(db, previous)
    return AvatarOut(avatar_url=None)


@router.post(
    "/members/{user_id}/password-reset",
    response_model=IssuedLinkOut,
    status_code=status.HTTP_201_CREATED,
)
def create_password_reset(
    user_id: int, body: ResetIn, db: Db, manager: Admin, request: Request, session: CurrentSession
) -> IssuedLinkOut:
    lock_live_session(request, db, manager, session)
    require_admin(manager)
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


@router.delete("/members/{user_id}/reset-request", status_code=status.HTTP_204_NO_CONTENT)
def dismiss_reset_request(
    user_id: int, db: Db, manager: Admin, request: Request, session: CurrentSession
) -> None:
    """Close a member's reset request without issuing a link (it wasn't them)."""
    lock_live_session(request, db, manager, session)
    require_admin(manager)
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    if user.reset_requested_at is not None:
        user.reset_requested_at = None
        activity.record(db, manager, "member.reset_request_dismissed", activity.member_target(user))
        db.commit()


# ---------------------------------------------------------------- invites


@router.get("/invites", response_model=list[InviteOut])
def list_invites(db: Db, manager: Manager) -> list[InviteOut]:
    creator, redeemer = aliased(User), aliased(User)
    query = (
        select(AccessLink, creator.username, redeemer.username)
        .outerjoin(creator, creator.id == AccessLink.created_by_id)
        .outerjoin(redeemer, redeemer.id == AccessLink.used_by_id)
        .where(AccessLink.kind == "invite")
        .order_by(AccessLink.created_at.desc())
        .limit(200)
    )
    if not manager.is_admin:
        query = query.where(AccessLink.role == "member")
    rows = db.execute(query)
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
def create_invite(
    body: InviteIn, db: Db, manager: Manager, request: Request, session: CurrentSession
) -> IssuedLinkOut:
    lock_live_session(request, db, manager, session)
    require_manager(manager)
    if body.role == "manager":
        require_admin(manager)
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
def revoke_invite(
    invite_id: int, db: Db, manager: Manager, request: Request, session: CurrentSession
) -> None:
    lock_live_session(request, db, manager, session)
    require_manager(manager)
    link = db.get(AccessLink, invite_id)
    if link is None or link.kind != "invite":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Invite not found.")
    if link.role == "manager":
        require_admin(manager)
    if link.used_at is None and link.revoked_at is None:
        link.revoked_at = datetime.now(UTC)
        activity.record(
            db, manager, "member.invite_revoked", ("invite", link.id, link.note or f"#{link.id}")
        )
        db.commit()
