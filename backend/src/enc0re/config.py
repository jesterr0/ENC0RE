"""Process configuration from environment variables.

Deployment-level settings only (connections, secrets, ports). Group rules and
branding are instance settings stored in the database (see enc0re.settings).
"""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DOCS_PATH = re.compile(r"(/[A-Za-z0-9_.-]+)+")
# Paths the app itself answers; the guide can't live under them.
RESERVED_PATHS = {"api", "media", "_app"}


class Config(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ENC0RE_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Enc0re's database (owned by this application, managed by Alembic).
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/enc0re"

    # TMDB-Service database, read-only. Empty means "not configured yet".
    # See docs/reference/decisions/0001-catalog-boundary.md for the tables read.
    catalog_database_url: str = ""

    # Empty disables browser setup; the local create-admin command remains available.
    setup_token: str = ""

    # Session cookie. Set secure_cookies=false only for plain-http local development.
    session_cookie_name: str = "enc0re_session"
    session_days: int = Field(default=30, ge=1)
    secure_cookies: bool = True

    # Directory holding the built SvelteKit frontend. Empty disables static serving.
    frontend_dir: str = str(Path(__file__).resolve().parents[3] / "frontend" / "build")

    # Serve the bundled user guide at this path, such as /docs. Empty: not served.
    docs_path: str = ""
    # Directory holding the built guide (`zensical build`). The image sets it.
    docs_dir: str = str(Path(__file__).resolve().parents[3] / "site")
    # Who may read it: anyone who reaches the site, or only signed-in members.
    docs_access: Literal["public", "members"] = "public"

    @field_validator("docs_path")
    @classmethod
    def _docs_path(cls, value: str) -> str:
        path = value.strip().rstrip("/")
        if not path:
            return ""
        if not DOCS_PATH.fullmatch(path) or path.split("/")[1] in RESERVED_PATHS:
            raise ValueError(
                "ENC0RE_DOCS_PATH must look like /docs: a path from the site root, of letters,"
                " digits, '-', '_' and '.', not under /api, /media or /_app"
            )
        return path

    # Uploaded branding images (a persistent volume in production).
    media_dir: str = str(Path(__file__).resolve().parents[2] / "media")

    # First-run branding seeds. Applied by `enc0re migrate` only when the
    # setting has never been stored; afterwards the UI is the source of truth.
    branding_site_name: str = ""
    # JSON, e.g. {"light": {"accent": "#3346c7"}, "dark": {"accent": "#9aa8ff"}}
    branding_palette: str = ""
    branding_logo_file: str = ""
    branding_favicon_file: str = ""

    # Extensions to load: their IDs (entry point names in group "enc0re.extensions"),
    # comma-separated (docs/reference/contracts/extensions.md). Installed but unlisted
    # extensions are never loaded.
    extensions: str = ""

    # Worker loop.
    worker_poll_seconds: float = Field(default=15.0, gt=0)

    log_level: str = "INFO"
    # Lowest level also stored for the staff log viewer (enc0re.logs).
    log_db_level: Literal["INFO", "WARNING", "ERROR"] = "WARNING"


@lru_cache
def get_config() -> Config:
    return Config()
