"""First-run setup, login, logout, and the current user."""

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text

from claims.auth.passwords import (
    hash_password,
    needs_rehash,
    password_problem,
    verify_password,
)
from claims.auth.sessions import create_session, end_session
from claims.config import get_config
from claims.models import User
from claims.settings import get_setting, set_setting
from claims.web.deps import CurrentSession, CurrentUser, Db

router = APIRouter(tags=["auth"])

SETUP_LOCK_ID = 7_340_002
USERNAME_PATTERN = r"^[A-Za-z0-9_.-]{2,64}$"


class UserOut(BaseModel):
    id: int
    username: str
    role: str


class MeOut(BaseModel):
    user: UserOut | None
    csrf_token: str | None
    needs_setup: bool
    group_name: str


class SetupIn(BaseModel):
    group_name: str = Field(min_length=1, max_length=100)
    username: str = Field(pattern=USERNAME_PATTERN)
    password: str


class LoginIn(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=1024)


def _user_out(user: User) -> UserOut:
    return UserOut(id=user.id, username=user.username, role=user.role)


def _set_cookie(response: Response, token: str) -> None:
    cfg = get_config()
    response.set_cookie(
        cfg.session_cookie_name,
        token,
        max_age=cfg.session_days * 86400,
        httponly=True,
        secure=cfg.secure_cookies,
        samesite="lax",
        path="/",
    )


def _needs_setup(db: Db) -> bool:
    return db.scalar(select(func.count()).select_from(User)) == 0


@router.get("/session", response_model=MeOut)
def get_session(db: Db, session: CurrentSession) -> MeOut:
    """Everything the frontend needs on load. Never fails for anonymous users."""
    return MeOut(
        user=_user_out(session.user) if session else None,
        csrf_token=session.csrf_token if session else None,
        needs_setup=_needs_setup(db),
        group_name=get_setting(db, "group.name"),
    )


@router.post("/setup", response_model=MeOut, status_code=status.HTTP_201_CREATED)
def first_run_setup(body: SetupIn, db: Db, response: Response) -> MeOut:
    """Create the first manager. Disabled once any user exists."""
    # Serialize concurrent setup attempts; the loser sees needs_setup == False.
    db.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": SETUP_LOCK_ID})
    if not _needs_setup(db):
        raise HTTPException(status.HTTP_409_CONFLICT, "Setup has already been completed.")
    if problem := password_problem(body.password):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, problem)
    user = User(username=body.username, password_hash=hash_password(body.password), role="manager")
    db.add(user)
    db.flush()
    set_setting(db, "group.name", body.group_name.strip(), actor_id=user.id)
    token, session = create_session(db, user, get_config().session_days)
    db.commit()
    _set_cookie(response, token)
    return MeOut(
        user=_user_out(user),
        csrf_token=session.csrf_token,
        needs_setup=False,
        group_name=body.group_name.strip(),
    )


@router.post("/auth/login", response_model=MeOut)
def login(body: LoginIn, db: Db, response: Response) -> MeOut:
    user = db.scalar(select(User).where(func.lower(User.username) == body.username.lower()))
    ok = verify_password(user.password_hash if user else None, body.password)
    if not ok or user is None or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid username or password.")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(body.password)
    token, session = create_session(db, user, get_config().session_days)
    db.commit()
    _set_cookie(response, token)
    return MeOut(
        user=_user_out(user),
        csrf_token=session.csrf_token,
        needs_setup=False,
        group_name=get_setting(db, "group.name"),
    )


@router.post("/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(db: Db, session: CurrentSession, _user: CurrentUser, response: Response) -> None:
    if session is not None:
        end_session(db, session)
        db.commit()
    response.delete_cookie(get_config().session_cookie_name, path="/")
