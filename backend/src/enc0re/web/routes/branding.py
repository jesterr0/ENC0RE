"""Branding API: public read, manager edits, image upload as a raw request body."""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from enc0re import activity
from enc0re.branding import (
    MAX_BYTES,
    ImageKind,
    ImageRejected,
    Palette,
    Scheme,
    branding,
    remove_image,
    store_image,
)
from enc0re.settings import set_setting
from enc0re.theming import Seasonal
from enc0re.web.deps import Admin, Db

router = APIRouter(tags=["branding"])


class ThemeChoice(BaseModel):
    id: int | None  # None: the built-in theme
    name: str
    css_url: str | None


class BrandingOut(BaseModel):
    site_name: str
    logo_url: str | None
    favicon_url: str | None
    background_url: str | None
    # The user guide's address, when this server serves it (ENC0RE_DOCS_PATH).
    docs_url: str | None
    palette: Palette  # the built-in theme's palette
    default_scheme: Scheme
    themes: list[ThemeChoice]
    default_theme_id: int | None
    site_css_url: str | None
    personal_css: bool
    seasonal: Seasonal


class BrandingPatch(BaseModel):
    # null resets to the default (the group name, the built-in palette).
    site_name: str | None = Field(default=None, max_length=100)
    palette: Palette | None = None
    default_scheme: Scheme | None = None


@router.get("/branding", response_model=BrandingOut)
def get_branding(db: Db) -> BrandingOut:
    """Public: the login page is branded too."""
    return BrandingOut(**branding(db))


@router.get("/branding/favicon", include_in_schema=False)
def get_favicon(db: Db) -> RedirectResponse:
    """The group's favicon at a fixed address, for the page's first paint.

    index.html is the same for every group, so it links here rather than to
    the built-in icon, which would show until branding loads.
    """
    url = branding(db)["favicon_url"] or "/favicon.svg"
    return RedirectResponse(url, status_code=307, headers={"Cache-Control": "no-cache"})


@router.patch("/branding", response_model=BrandingOut)
def update_branding(body: BrandingPatch, db: Db, manager: Admin) -> BrandingOut:
    keys = ("branding.site_name", "branding.palette", "branding.default_scheme")
    with activity.watch_settings(db, manager, "settings.branding", keys):
        _apply_branding(body, db, manager)
    db.commit()
    return BrandingOut(**branding(db))


def _apply_branding(body: BrandingPatch, db: Db, manager: Admin) -> None:
    if "site_name" in body.model_fields_set:
        name = body.site_name.strip() if body.site_name else None
        set_setting(db, "branding.site_name", name or None, actor_id=manager.id)
    if "palette" in body.model_fields_set:
        value = body.palette.model_dump() if body.palette else None
        set_setting(db, "branding.palette", value, actor_id=manager.id)
    if "default_scheme" in body.model_fields_set:
        set_setting(db, "branding.default_scheme", body.default_scheme, actor_id=manager.id)


async def upload_body(request: Request, kind: ImageKind) -> bytes:
    """Read the raw body, stopping as soon as it exceeds the kind's size limit."""
    limit = MAX_BYTES[kind]
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE, f"The {kind} must be at most {limit // 1024} KB."
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.put("/branding/{kind}", response_model=BrandingOut)
def upload_image(
    kind: ImageKind, db: Db, manager: Admin, data: bytes = Depends(upload_body)
) -> BrandingOut:
    """Body: the image bytes. The type is detected from the bytes, not the headers."""
    try:
        store_image(db, kind, data, manager.id)
    except ImageRejected as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    activity.record(db, manager, "settings.branding_image", ("site", None, kind), change="uploaded")
    db.commit()
    return BrandingOut(**branding(db))


@router.delete("/branding/{kind}", response_model=BrandingOut)
def delete_image(kind: ImageKind, db: Db, manager: Admin) -> BrandingOut:
    remove_image(db, kind, manager.id)
    activity.record(db, manager, "settings.branding_image", ("site", None, kind), change="removed")
    db.commit()
    return BrandingOut(**branding(db))
