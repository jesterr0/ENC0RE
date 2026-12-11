"""The user guide (docs/, built by Zensical) served at ENC0RE_DOCS_PATH, when set.

The build's links are relative, so one build works at any path. Its 404 page
links to the published site's absolute paths, so a missing page gets a plain 404.

ENC0RE_DOCS_DIR can point at any static build with an index.html, such as a
group's own guide. With ENC0RE_DOCS_ACCESS=members only signed-in members can
read it: anyone else is sent to sign in and brought back to the page after.
"""

import logging
import re
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse

from enc0re.auth.totp import setup_required
from enc0re.config import get_config
from enc0re.web.deps import CurrentSession, Db

log = logging.getLogger(__name__)

# The theme's own files carry a content hash (main.66234c7e.min.css): a changed
# file has a new name, so a browser may keep one for good instead of asking
# again on every page view.
HASHED_ASSET = re.compile(r"^assets/.+\.[0-9a-f]{8}\.min\.(css|js)$")


def docs_root() -> Path | None:
    """The built guide's directory when it is to be served, else None."""
    cfg = get_config()
    if not cfg.docs_path:
        return None
    root = Path(cfg.docs_dir).resolve()
    index = (root / "index.html").resolve()
    return root if index.is_relative_to(root) and index.is_file() else None


def docs_url() -> str | None:
    """Where the guide is served, for links in the app; None when it isn't."""
    return f"{get_config().docs_path}/" if docs_root() else None


def _refusal(request: Request, db: Db, session: CurrentSession) -> RedirectResponse | None:
    """Where to send a reader who may not see a members-only guide; None to serve it."""
    if session is None:
        here = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        return RedirectResponse(f"/login?next={quote(here, safe='')}", status_code=303)
    if setup_required(db, session.user):
        # The app's home page asks them to turn two-factor on first.
        return RedirectResponse("/", status_code=303)
    return None


def mount_docs(app: FastAPI) -> None:
    """Add the guide's routes (before the frontend's catch-all) when configured."""
    cfg = get_config()
    if not cfg.docs_path:
        return
    root = docs_root()
    if root is None:
        log.warning(
            "ENC0RE_DOCS_PATH is %s but %s holds no built guide; not serving it",
            cfg.docs_path,
            cfg.docs_dir,
        )
        return
    prefix = cfg.docs_path
    members_only = cfg.docs_access == "members"
    # Members-only pages must not be kept by a shared cache (a proxy or CDN).
    cache = "private, no-cache" if members_only else "no-cache"

    @app.get(prefix, include_in_schema=False)
    def docs_home() -> RedirectResponse:
        return RedirectResponse(f"{prefix}/", status_code=308)

    @app.get(prefix + "/{path:path}", include_in_schema=False)
    def docs_page(path: str, request: Request, db: Db, session: CurrentSession):
        if members_only and (refusal := _refusal(request, db, session)):
            return refusal
        candidate = (root / path).resolve()
        if candidate.is_relative_to(root):
            if candidate.is_dir():
                # Pages link relative to their own folder, so it must end in "/".
                if path and not path.endswith("/"):
                    return RedirectResponse(f"{prefix}/{path}/", status_code=308)
                candidate = (candidate / "index.html").resolve()
            if candidate.is_relative_to(root) and candidate.is_file():
                headers = {"Cache-Control": cache}
                if HASHED_ASSET.match(path):
                    scope = "private" if members_only else "public"
                    headers["Cache-Control"] = f"{scope}, max-age=31536000, immutable"
                return FileResponse(candidate, headers=headers)
        return PlainTextResponse("Not Found", status_code=404)
