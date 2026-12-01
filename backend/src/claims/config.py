"""Process configuration from environment variables.

Deployment-level settings only (connections, secrets, ports). Group rules and
branding are instance settings stored in the database (see claims.settings).
"""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Config(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CLAIMS_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # Claims database (owned by this application, managed by Alembic).
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/claims"

    # TMDB-Service database, read-only. Empty means "not configured yet".
    # See docs/decisions/0001-catalog-boundary.md for the tables read.
    catalog_database_url: str = ""

    # Session cookie. Set secure_cookies=false only for plain-http local development.
    session_cookie_name: str = "claims_session"
    session_days: int = Field(default=30, ge=1)
    secure_cookies: bool = True

    # Directory holding the built SvelteKit frontend. Empty disables static serving.
    frontend_dir: str = str(Path(__file__).resolve().parents[3] / "frontend" / "build")

    # Worker loop.
    worker_poll_seconds: float = Field(default=15.0, gt=0)

    log_level: str = "INFO"


@lru_cache
def get_config() -> Config:
    return Config()
