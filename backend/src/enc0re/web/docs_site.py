"""The user guide (docs/, built by Zensical) served at ENC0RE_DOCS_PATH, when set.

The build's links are relative, so one build works at any path. Its 404 page
links to the published site's absolute paths, so a missing page gets a plain 404.
"""

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, PlainTextResponse, RedirectResponse

from enc0re.config import get_config

log = logging.getLogger(__name__)


def docs_root() -> Path | None:
    """The built guide's directory when it is to be served, else None."""
    cfg = get_config()
    if not cfg.docs_path:
        return None
    root = Path(cfg.docs_dir).resolve()
    return root if (root / "index.html").is_file() else None


def docs_url() -> str | None:
    """Where the guide is served, for links in the app; None when it isn't."""
    return f"{get_config().docs_path}/" if docs_root() else None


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

    @app.get(prefix, include_in_schema=False)
    def docs_home() -> RedirectResponse:
        return RedirectResponse(f"{prefix}/", status_code=308)

    @app.get(prefix + "/{path:path}", include_in_schema=False)
    def docs_page(path: str):
        candidate = (root / path).resolve()
        if candidate.is_relative_to(root):
            if candidate.is_dir():
                # Pages link relative to their own folder, so it must end in "/".
                if path and not path.endswith("/"):
                    return RedirectResponse(f"{prefix}/{path}/", status_code=308)
                candidate = candidate / "index.html"
            if candidate.is_file():
                return FileResponse(candidate, headers={"Cache-Control": "no-cache"})
        return PlainTextResponse("Not Found", status_code=404)
