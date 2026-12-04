"""Programmatic Alembic access, shared by the CLI and the tests."""

from pathlib import Path

from alembic import command
from alembic.config import Config as AlembicConfig

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def alembic_config(database_url: str | None = None) -> AlembicConfig:
    cfg = AlembicConfig()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    cfg.set_main_option("path_separator", "os")
    if database_url:
        # ConfigParser interpolation treats % specially.
        cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


# Development builds before 0.1.0 had migrations 0001-0012, squashed into 0001
# before release. A database at the old head has exactly the squashed schema.
# So no later migration may use the ID "0012": the numbering goes 0011, 0013.
SQUASHED = {"0012": "0001"}


def _restamp_squashed(database_url: str | None) -> None:
    from sqlalchemy import create_engine, inspect, text

    from enc0re.config import get_config

    engine = create_engine(database_url or get_config().database_url)
    try:
        with engine.begin() as conn:
            if not inspect(conn).has_table("alembic_version"):
                return
            current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
            if current in SQUASHED:
                conn.execute(
                    text("UPDATE alembic_version SET version_num = :new"),
                    {"new": SQUASHED[current]},
                )
    finally:
        engine.dispose()


def upgrade(database_url: str | None = None, revision: str = "head") -> None:
    _restamp_squashed(database_url)
    command.upgrade(alembic_config(database_url), revision)


def downgrade(database_url: str | None, revision: str) -> None:
    command.downgrade(alembic_config(database_url), revision)


def revision(message: str, database_url: str | None = None) -> None:
    """Autogenerate a candidate revision. Always review the result by hand."""
    command.revision(alembic_config(database_url), message=message, autogenerate=True)
