"""Serialize account changes and the redemption of credentials they can revoke."""

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from enc0re.auth.sessions import end_all_sessions, end_other_sessions
from enc0re.auth.tokens import revoke_all_tokens
from enc0re.models import AccessLink, LoginChallenge, User
from enc0re.models.users import Role

MEMBER_ACCESS_LOCK = 7_340_002


def lock_member_access(db: Session) -> None:
    db.execute(select(func.pg_advisory_xact_lock(MEMBER_ACCESS_LOCK)))


def has_other_active_admin(db: Session, user: User) -> bool:
    return bool(
        db.scalar(
            select(User.id)
            .where(User.role == "admin", User.is_active.is_(True), User.id != user.id)
            .limit(1)
        )
    )


def set_member_access(db: Session, user: User, *, role: Role, active: bool) -> None:
    """Apply an authorized change while holding the member access lock."""
    if user.is_admin and (role != "admin" or not active):
        _revoke_links(
            db,
            AccessLink.created_by_id == user.id,
            (AccessLink.kind == "password_reset") | (AccessLink.role == "manager"),
        )
    if user.role != role or not active:
        end_member_logins(db, user)
    if not active:
        revoke_all_tokens(db, user.id)
    user.role = role
    user.is_active = active


def end_member_logins(db: Session, user: User, *, keep_session_id: int | None = None) -> None:
    if keep_session_id is None:
        end_all_sessions(db, user.id)
    else:
        end_other_sessions(db, user.id, keep_session_id)
    user.totp_pending_secret = None
    user.reset_requested_at = None
    db.execute(delete(LoginChallenge).where(LoginChallenge.user_id == user.id))
    _revoke_links(db, AccessLink.user_id == user.id, AccessLink.kind == "password_reset")


def revoke_member_credentials(
    db: Session, user: User, *, keep_session_id: int | None = None
) -> None:
    """Invalidate everything issued before a credential recovery or factor change."""
    end_member_logins(db, user, keep_session_id=keep_session_id)
    revoke_all_tokens(db, user.id)


def _revoke_links(db: Session, *criteria) -> None:
    db.execute(
        update(AccessLink)
        .where(
            *criteria,
            AccessLink.used_at.is_(None),
            AccessLink.revoked_at.is_(None),
            AccessLink.expires_at > func.now(),
        )
        .values(revoked_at=func.now())
    )
