"""FastAPI application: JSON API under /api, built frontend everywhere else."""

from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import FileResponse, JSONResponse

from enc0re.branding import CONTENT_TYPES, media_path
from enc0re.claiming import ClaimError
from enc0re.config import get_config
from enc0re.contribution import ContributionError
from enc0re.forum import ForumError
from enc0re.ingest import IngestError
from enc0re.tools import ToolError
from enc0re.version import version_info
from enc0re.web.deps import csrf_protect
from enc0re.web.docs_site import mount_docs
from enc0re.web.routes import (
    activity,
    auth,
    blocks,
    branding,
    catalog,
    checklists,
    contribution,
    forum,
    group,
    inbox,
    ingest,
    labels,
    logs,
    members,
    ops,
    overview,
    read_api,
    read_api_write,
    releases,
    requests,
    review,
    source_jobs,
    sources,
    stats,
    suggestion_removals,
    suggestions,
    theming,
    tokens,
    tools,
    two_factor,
    worker_status,
)
from enc0re.web.routes import claims as claim_routes
from enc0re.web.security import (
    LOGIN_FAILURES,
    LOGIN_WINDOW_SECONDS,
    RESET_REQUEST_WINDOW_SECONDS,
    RESET_REQUESTS,
    FailureLimiter,
    SecurityHeaders,
)


def create_app() -> FastAPI:
    app = FastAPI(
        title="Enc0re",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        max_body_size=4 * 1024 * 1024,  # Match the largest supported upload.
    )
    app.add_middleware(SecurityHeaders)
    app.state.login_limiter = FailureLimiter(LOGIN_FAILURES, LOGIN_WINDOW_SECONDS)
    app.state.reset_request_limiter = FailureLimiter(
        RESET_REQUESTS, RESET_REQUEST_WINDOW_SECONDS, what="password reset requests"
    )

    api = APIRouter(prefix="/api", dependencies=[Depends(csrf_protect)])

    @api.get("/health", tags=["meta"])
    def health() -> dict:
        return {"status": "ok"}

    @api.get("/version", tags=["meta"])
    def get_version() -> dict:
        """Public: the core version and the extension contract versions it supports."""
        return version_info()

    api.include_router(auth.router)
    api.include_router(catalog.router)
    api.include_router(checklists.router)
    api.include_router(members.router)
    api.include_router(group.router)
    api.include_router(claim_routes.router)
    api.include_router(suggestions.router)
    api.include_router(suggestion_removals.router)
    api.include_router(inbox.router)
    api.include_router(branding.router)
    api.include_router(sources.router)
    api.include_router(source_jobs.router)
    api.include_router(worker_status.router)
    api.include_router(releases.router)
    api.include_router(review.router)
    api.include_router(theming.router)
    api.include_router(tokens.router)
    api.include_router(contribution.router)
    api.include_router(labels.router)
    api.include_router(blocks.router)
    api.include_router(tools.router)
    api.include_router(forum.router)
    api.include_router(activity.router)
    api.include_router(two_factor.router)
    api.include_router(stats.router)
    api.include_router(requests.router)
    api.include_router(overview.router)
    api.include_router(ops.router)
    api.include_router(logs.router)
    app.include_router(api)
    # Read API v1 for members' tools: personal API tokens only, no cookie, no CSRF.
    app.include_router(read_api.router)
    app.include_router(read_api_write.router)
    # Bearer-token API for release sources: no cookie, so no CSRF check.
    app.include_router(ingest.router)
    app.include_router(source_jobs.adapter_router)

    app.include_router(theming.media_router)  # /media/css/..., before /media/{name}

    @app.get("/media/{name}", include_in_schema=False)
    def media(name: str) -> FileResponse:
        path = media_path(name)
        if path is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        return FileResponse(
            path,
            media_type=CONTENT_TYPES[path.suffix.lstrip(".")],
            headers={
                # Names are content hashes, so a file never changes.
                "Cache-Control": "public, max-age=31536000, immutable",
                "X-Content-Type-Options": "nosniff",
                # Opened directly, an image (even an SVG) gets no script and no origin.
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
            },
        )

    @app.exception_handler(ClaimError)
    @app.exception_handler(IngestError)
    @app.exception_handler(ContributionError)
    @app.exception_handler(ToolError)
    @app.exception_handler(ForumError)
    def claim_error(
        _request: Request,
        exc: ClaimError | IngestError | ContributionError | ToolError | ForumError,
    ) -> JSONResponse:
        # detail is an object with a stable `code` and a human `message`.
        return JSONResponse({"detail": exc.detail()}, status_code=exc.status)

    mount_docs(app)
    frontend = Path(get_config().frontend_dir) if get_config().frontend_dir else None
    if frontend and (frontend / "index.html").is_file():
        _mount_frontend(app, frontend)
    return app


def _mount_frontend(app: FastAPI, root: Path) -> None:
    """Serve the static SvelteKit build with an SPA fallback to index.html."""
    root = root.resolve()
    index = (root / "index.html").resolve()
    if not index.is_relative_to(root):
        return

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        candidate = (root / path).resolve()
        if path and candidate.is_relative_to(root) and candidate.is_file():
            # Hashed build assets never change; everything else must revalidate.
            immutable = "/_app/immutable/" in candidate.as_posix()
            headers = (
                {"Cache-Control": "public, max-age=31536000, immutable"}
                if immutable
                else {"Cache-Control": "no-cache"}
            )
            return FileResponse(candidate, headers=headers)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
