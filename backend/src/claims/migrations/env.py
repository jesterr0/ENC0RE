"""Alembic environment.

Run through `claims migrate` (claims.cli), which builds the Alembic config in
code, so no alembic.ini is needed in an installed image. A PostgreSQL advisory
lock serializes concurrent starts of web and worker containers.
"""

from alembic import context
from sqlalchemy import create_engine, text

import claims.models  # noqa: F401  (registers every table on Base.metadata)
from claims.config import get_config
from claims.db import Base

MIGRATION_LOCK_ID = 7_340_001  # arbitrary, stable

config = context.config
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url") or get_config().database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = config.get_main_option("sqlalchemy.url") or get_config().database_url
    engine = create_engine(url)
    with engine.connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(:id)"), {"id": MIGRATION_LOCK_ID})
        connection.commit()
        try:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
        finally:
            connection.execute(
                text("SELECT pg_advisory_unlock(:id)"), {"id": MIGRATION_LOCK_ID}
            )
            connection.commit()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
