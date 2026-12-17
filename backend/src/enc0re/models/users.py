"""Members, managers, and their login sessions."""

from datetime import datetime
from typing import Literal, get_args

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from enc0re.db import Base

USERNAME_PATTERN = r"^[A-Za-z0-9_.-]{2,64}$"
EMAIL_PATTERN = r"^[^\s@\x00]+@[^\s@\x00]+\.[^\s@\x00]+$"

Role = Literal["admin", "manager", "member"]
InviteRole = Literal["manager", "member"]
ROLES = get_args(Role)


class User(Base):
    __tablename__ = "app_user"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str] = mapped_column(String(64))
    email: Mapped[str | None] = mapped_column(String(254))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16))
    is_active: Mapped[bool] = mapped_column(default=True, server_default="true")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Last used the site or an API token: written with the session's or token's
    # own 5-minute touch (enc0re.auth.sessions, enc0re.auth.tokens), so it lags by
    # up to that much.
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Asked for a password reset from the sign-in page (enc0re.auth.reset_requests);
    # cleared when they sign in, a reset link is issued, or their logins are ended.
    reset_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Appearance. None means the site default (enc0re.branding).
    theme_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("theme.id", ondelete="SET NULL")
    )
    # True: the built-in theme even when the site default is another (theme_id is then NULL).
    builtin_theme: Mapped[bool] = mapped_column(default=False, server_default="false")
    color_scheme: Mapped[str | None] = mapped_column(String(8))
    # False: this member never sees the site's seasonal effects (branding.seasonal).
    time_zone: Mapped[str | None] = mapped_column(String(64))
    date_format: Mapped[str | None] = mapped_column(String(3))
    seasonal_effects: Mapped[bool] = mapped_column(default=True, server_default="true")
    # Avatar file in the media dir (enc0re.avatars), or None.
    avatar: Mapped[str | None] = mapped_column(String(64))
    # Personal CSS, shown only to this member; checked by enc0re.css.check_css.
    custom_css: Mapped[str] = mapped_column(Text, server_default="")
    # Two-factor login (enc0re.auth.totp, docs/scope/two-factor.md). totp_secret is
    # the base32 key while two-factor is on; pending holds a key until confirmed.
    totp_secret: Mapped[str | None] = mapped_column(String(64))
    totp_pending_secret: Mapped[str | None] = mapped_column(String(64))
    totp_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The last 30-second step a code was accepted for; older or equal steps are refused.
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger)

    sessions: Mapped[list["UserSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )
    api_tokens: Mapped[list["ApiToken"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        CheckConstraint("role IN ('admin', 'manager', 'member')", name="role"),
        CheckConstraint("color_scheme IN ('dark', 'light')", name="color_scheme"),
        # Usernames are unique regardless of case.
        Index("uq_app_user_username_lower", func.lower(username), unique=True),
    )

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_staff(self) -> bool:
        return self.role in ("admin", "manager")

    @property
    def two_factor_enabled(self) -> bool:
        return self.totp_secret is not None


class UserSession(Base):
    """Server-side session. The cookie holds a random token; only its hash is stored."""

    __tablename__ = "user_session"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    csrf_token: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    user: Mapped[User] = relationship(back_populates="sessions")


class ApiToken(Base):
    """A member's personal API token for the read API (/api/v1).

    Only the token's SHA-256 is stored. Revoking a token deletes its row.
    """

    __tablename__ = "api_token"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # "read" or "write" (write also reads). Tokens made before scopes are "read".
    scope: Mapped[str] = mapped_column(String(8), server_default="read")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(back_populates="api_tokens")


class RecoveryCode(Base):
    """A single-use two-factor recovery code. Only its SHA-256 is stored."""

    __tablename__ = "recovery_code"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LoginChallenge(Base):
    """The step between a right password and a right two-factor code.

    The client holds a random token; only its hash is stored. It lasts a few
    minutes and allows a few code attempts (enc0re.auth.totp).
    """

    __tablename__ = "login_challenge"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")

    user: Mapped[User] = relationship()
