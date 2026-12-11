"""Themes, site CSS and assets (managers); appearance (each member); the CSS files."""

from typing import Literal
from zoneinfo import available_timezones

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from enc0re import activity
from enc0re.branding import Palette
from enc0re.css import CssRejected, check_css
from enc0re.models import Theme
from enc0re.settings import get_setting, set_setting
from enc0re.theming import (
    BUILTIN_THEME,
    DEFAULT_THEME_NAME,
    MAX_ASSET_BYTES,
    AssetRejected,
    DateFormat,
    Seasonal,
    appearance,
    asset_list,
    default_theme_id,
    personal_enabled,
    remove_asset,
    site_text,
    store_asset,
    stylesheet,
    themes,
)
from enc0re.web.deps import Admin, CurrentUser, Db, current_session

router = APIRouter(tags=["theming"])
# Outside /api: no CSRF check, no session needed.
media_router = APIRouter(include_in_schema=False)


def _css(value: str | None) -> str:
    try:
        return check_css(value)
    except CssRejected as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None


class CssIn(BaseModel):
    css: str


@router.post("/theming/check-css", status_code=status.HTTP_204_NO_CONTENT)
def check_css_only(body: CssIn, _user: CurrentUser) -> None:
    """Check CSS without storing it, so an editor previews only CSS that would save."""
    _css(body.css)


# ---------------------------------------------------------------- managers


class ThemeOut(BaseModel):
    id: int
    name: str
    palette: Palette
    css: str


class AssetOut(BaseModel):
    file: str
    label: str
    bytes: int
    url: str


class ThemingOut(BaseModel):
    site_css: str
    personal_css: bool
    default_theme_id: int | None
    seasonal: Seasonal
    themes: list[ThemeOut]
    assets: list[AssetOut]


class ThemingPatch(BaseModel):
    site_css: str | None = None
    personal_css: bool | None = None
    # null picks the built-in theme.
    default_theme_id: int | None = None
    seasonal: Seasonal | None = None


class ThemeIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    palette: Palette = Field(default_factory=Palette)
    css: str = ""


class ThemePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    palette: Palette | None = None
    css: str | None = None


def _theme_out(theme: Theme) -> ThemeOut:
    return ThemeOut(
        id=theme.id, name=theme.name, palette=Palette.model_validate(theme.palette), css=theme.css
    )


def _theming(db: Db) -> ThemingOut:
    return ThemingOut(
        site_css=site_text(db),
        personal_css=personal_enabled(db),
        default_theme_id=default_theme_id(db),
        seasonal=get_setting(db, "branding.seasonal"),
        themes=[_theme_out(t) for t in themes(db)],
        assets=[AssetOut(**a) for a in asset_list(db)],
    )


def _name(db: Db, name: str, theme_id: int | None = None) -> str:
    name = name.strip()
    if not name:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "A theme needs a name.")
    clash = db.scalar(
        select(Theme.id).where(func.lower(Theme.name) == name.lower(), Theme.id != (theme_id or 0))
    )
    if name.lower() == DEFAULT_THEME_NAME.lower() or clash is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"A theme named {name!r} already exists.")
    return name


def _get_theme(db: Db, theme_id: int) -> Theme:
    theme = db.get(Theme, theme_id)
    if theme is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such theme.")
    return theme


@router.get("/theming", response_model=ThemingOut)
def get_theming(db: Db, _manager: Admin) -> ThemingOut:
    return _theming(db)


@router.patch("/theming", response_model=ThemingOut)
def update_theming(body: ThemingPatch, db: Db, manager: Admin) -> ThemingOut:
    keys = (
        "branding.site_css",
        "branding.personal_css",
        "branding.default_theme",
        "branding.seasonal",
    )
    with activity.watch_settings(
        db, manager, "settings.theming", keys, long=("branding.site_css",)
    ):
        _apply_theming(body, db, manager)
    db.commit()
    return _theming(db)


def _apply_theming(body: ThemingPatch, db: Db, manager: Admin) -> None:
    fields = body.model_fields_set
    if "site_css" in fields:
        set_setting(db, "branding.site_css", _css(body.site_css), actor_id=manager.id)
    if "personal_css" in fields and body.personal_css is not None:
        set_setting(db, "branding.personal_css", body.personal_css, actor_id=manager.id)
    if body.seasonal is not None:
        set_setting(db, "branding.seasonal", body.seasonal, actor_id=manager.id)
    if "default_theme_id" in fields:
        if body.default_theme_id is not None:
            _get_theme(db, body.default_theme_id)
        set_setting(db, "branding.default_theme", body.default_theme_id, actor_id=manager.id)


@router.post("/theming/themes", response_model=ThemeOut, status_code=status.HTTP_201_CREATED)
def create_theme(body: ThemeIn, db: Db, manager: Admin) -> ThemeOut:
    theme = Theme(name=_name(db, body.name), palette=body.palette.model_dump(), css=_css(body.css))
    db.add(theme)
    try:
        db.flush()
        activity.record(db, manager, "settings.theme_created", ("theme", theme.id, theme.name))
        db.commit()
    except IntegrityError:  # a concurrent create with the same name
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "That theme name is taken.") from None
    return _theme_out(theme)


@router.patch("/theming/themes/{theme_id}", response_model=ThemeOut)
def update_theme(theme_id: int, body: ThemePatch, db: Db, manager: Admin) -> ThemeOut:
    theme = _get_theme(db, theme_id)
    before = {"name": theme.name, "palette": theme.palette, "css": theme.css}
    if body.name is not None:
        theme.name = _name(db, body.name, theme.id)
    if body.palette is not None:
        theme.palette = body.palette.model_dump()
    if body.css is not None:
        theme.css = _css(body.css)
    after = {"name": theme.name, "palette": theme.palette, "css": theme.css}
    diff = activity.changes(before, after, long=("css",))
    try:
        if diff:
            activity.record(
                db, manager, "settings.theme_edited", ("theme", theme.id, theme.name), changes=diff
            )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "That theme name is taken.") from None
    return _theme_out(theme)


@router.delete("/theming/themes/{theme_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_theme(theme_id: int, db: Db, manager: Admin) -> None:
    """Members who picked it fall back to the site default (ON DELETE SET NULL)."""
    theme = _get_theme(db, theme_id)
    activity.record(db, manager, "settings.theme_deleted", ("theme", theme.id, theme.name))
    db.delete(theme)
    if get_setting(db, "branding.default_theme") == theme_id:  # back to the built-in theme
        set_setting(db, "branding.default_theme", None, actor_id=manager.id)
    db.commit()


async def _asset_body(request: Request) -> bytes:
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_ASSET_BYTES:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"A file must be at most {MAX_ASSET_BYTES // 1024} KB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/theming/assets", response_model=AssetOut, status_code=status.HTTP_201_CREATED)
async def upload_asset(
    request: Request, db: Db, manager: Admin, label: str = Query("", max_length=200)
) -> AssetOut:
    """Body: the file's bytes. The type is detected from the bytes, not the headers."""
    data = await _asset_body(request)
    try:
        entry = store_asset(db, data, label, manager.id)
    except AssetRejected as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    activity.record(
        db, manager, "settings.asset_uploaded", ("asset", None, entry["label"] or entry["file"])
    )
    db.commit()
    return AssetOut(**entry, url=f"/media/{entry['file']}")


@router.delete("/theming/assets/{name}", status_code=status.HTTP_204_NO_CONTENT)
def delete_asset(name: str, db: Db, manager: Admin) -> None:
    if not remove_asset(db, name, manager.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such file.")
    activity.record(db, manager, "settings.asset_deleted", ("asset", None, name))
    db.commit()


# ---------------------------------------------------------------- members


class AppearanceOut(BaseModel):
    theme_id: int | None
    color_scheme: Literal["dark", "light"] | None
    custom_css: str
    css_url: str | None
    personal_css: bool
    seasonal_effects: bool
    time_zone: str | None
    date_format: DateFormat | None


class AppearancePatch(BaseModel):
    # null means "the site default"; 0 (BUILTIN_THEME) the built-in theme.
    theme_id: int | None = None
    color_scheme: Literal["dark", "light"] | None = None
    custom_css: str | None = None
    seasonal_effects: bool | None = None
    time_zone: str | None = Field(default=None, max_length=64)
    date_format: DateFormat | None = None


def _appearance(db: Db, user) -> AppearanceOut:
    return AppearanceOut(
        **appearance(db, user), custom_css=user.custom_css or "", personal_css=personal_enabled(db)
    )


@router.get("/account/appearance", response_model=AppearanceOut)
def get_appearance(db: Db, user: CurrentUser) -> AppearanceOut:
    return _appearance(db, user)


@router.patch("/account/appearance", response_model=AppearanceOut)
def update_appearance(body: AppearancePatch, db: Db, user: CurrentUser) -> AppearanceOut:
    fields = body.model_fields_set
    if "time_zone" in fields:
        if body.time_zone is not None and body.time_zone not in available_timezones():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown time zone.")
        user.time_zone = body.time_zone
    if "date_format" in fields:
        user.date_format = body.date_format
    if "theme_id" in fields:
        if body.theme_id not in (None, BUILTIN_THEME):
            _get_theme(db, body.theme_id)
        user.builtin_theme = body.theme_id == BUILTIN_THEME
        user.theme_id = None if body.theme_id == BUILTIN_THEME else body.theme_id
    if "color_scheme" in fields:
        user.color_scheme = body.color_scheme
    if body.seasonal_effects is not None:
        user.seasonal_effects = body.seasonal_effects
    if "custom_css" in fields:
        css = _css(body.custom_css)
        if css and not personal_enabled(db):
            raise HTTPException(status.HTTP_409_CONFLICT, "Personal CSS is turned off here.")
        user.custom_css = css
    db.commit()
    return _appearance(db, user)


# ---------------------------------------------------------------- stylesheets


@media_router.get("/media/css/{name}")
def css_file(name: str, request: Request, db: Db) -> Response:
    personal = name.startswith("user-")
    if personal:
        session = current_session(request, db)
        if session is None or not name.startswith(f"user-{session.user_id}-"):
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, headers={"Cache-Control": "private, no-store"}
            )
    text = stylesheet(db, name)
    cache = "private, no-store" if personal else "public, max-age=31536000, immutable"
    if text is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, headers={"Cache-Control": cache} if personal else None
        )
    return Response(
        text,
        media_type="text/css; charset=utf-8",
        headers={
            # The name carries the hash of the text, so a URL never changes meaning.
            "Cache-Control": cache,
            "X-Content-Type-Options": "nosniff",
        },
    )
