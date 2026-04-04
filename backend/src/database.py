from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import structlog
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from src.config import get_settings

logger = structlog.get_logger(__name__)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models.

    All models inherit from this to share metadata and the mapper registry.
    """


def create_engine():
    """Create the async SQLAlchemy engine from config.

    Uses asyncpg as the driver (faster than psycopg2 for async workloads).
    Pool settings are conservative for the Railway free tier.
    """
    settings = get_settings()
    return create_async_engine(
        settings.database_url,
        echo=settings.environment == "development",
        pool_size=5,
        max_overflow=10,
        pool_pre_ping=True,  # Detect stale connections before using them
    )


engine = create_engine()

# Session factory — each call produces a new async session bound to `engine`.
# Expire_on_commit=False prevents SQLAlchemy from expiring all attributes after
# a commit, which would trigger lazy loads (unsupported in async context).
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


@asynccontextmanager
async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """Async context manager that yields a database session.

    Automatically commits on success and rolls back on exception.
    Use as: ``async with get_db() as db: ...``

    Yields:
        An active AsyncSession bound to the connection pool.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    """Create all tables defined in ORM models (for dev/testing only).

    In production, use Alembic migrations instead. This function exists
    so you can spin up a fresh test database without running migrations.
    """
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    logger.info("database.initialized")
