from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.ext.asyncio import async_engine_from_config
from sqlalchemy.pool import NullPool

# Import Base and all models so Alembic can see the full schema.
# The models must be imported BEFORE target_metadata is set — otherwise
# Alembic's autogenerate won't know about the tables.
from src.config import get_settings
from src.database import Base
import src.models  # noqa: F401 — registers all ORM models on Base.metadata

config = context.config

# Wire up Python logging from alembic.ini
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# This is the schema Alembic compares against the live DB to generate diffs.
target_metadata = Base.metadata


def get_url() -> str:
    """Get the database URL from app settings, not from alembic.ini.

    This centralises config in one place (.env / Settings) rather than
    duplicating the URL in alembic.ini.
    """
    return get_settings().database_url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode — generate SQL without connecting.

    Useful for reviewing what SQL will be executed or for DBAs who need
    to run migrations manually.
    """
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):
    """Run migrations synchronously within an existing connection."""
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations asynchronously.

    This is the key difference from the default Alembic template:
    asyncpg requires an async engine. We use NullPool to avoid keeping
    connections open after the migration completes.
    """
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_url()

    # NullPool: don't pool connections for migration runs — they're one-shot.
    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    """Entry point for online migration mode (the normal case)."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
