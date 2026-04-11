from __future__ import annotations

# Type hint for async generators, used in get_db()'s return type.
from collections.abc import AsyncGenerator

# Decorator that turns a generator function into a context manager,
# allowin git to be used with "async with"
from contextlib import asynccontextmanager

# Structured loggin library - logs stored in format of key-value pairs
import structlog

# SQLAlchemy's async toolkit:
# - AsyncSession: a session class that support async/await
# - async_sessionmaker: a factory that creates AsyncSession instances
# - create_async_engine: creates the datbase connection using an async driver
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

# The base class that all ORM models must inherit from so SQLAlchemy
# can track their table definitions and relationships.
from sqlalchemy.orm import DeclarativeBase

# Import the settings loader from config.py so we can read
# the database URL and environment setting
from src.config import get_settings

# Create a logger scoped to this module's name ("src.database").
# This means every log entry from this file is tagged with its origin.
logger = structlog.get_logger(__name__)

# All database models will inherit from this class.
# It gives SQLAlchemy a shared registry to track every table and their
# relationships in one place
class Base(DeclarativeBase):
    """Base class for all SQLAlchemy ORM models.

    All models inherit from this to share metadata and the mapper registry.
    """


def create_engine():
    """Create the async SQLAlchemy engine from config.

    Uses asyncpg as the driver (faster than psycopg2 for async workloads).
    Pool settings are conservative for the Railway free tier.
    """

    # Load the application settings
    settings = get_settings()
    return create_async_engine(
        # The PostgreSQL connection string
        settings.database_url,
        # When True, prints every SQL query to the console.
        # Only enabled in development for debugging.
        echo=settings.environment == "development",
        pool_size=5, # keep 5 persistent connections open and ready in pool
        max_overflow=10, # if all 5 are busy, allow up to 10 extra temporary connections
        pool_pre_ping=True,  # Detect stale connections before using them
    )

# create engine once when this module is first imported.
# every part of app shares this single engine instance.
engine = create_engine()

# Session factory — each call produces a new async session bound to `engine`.
# Expire_on_commit=False prevents SQLAlchemy from expiring all attributes after
# a commit, which would trigger lazy loads (unsupported in async context).
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

# gets called when it needs to interact with database
# transforms this function into an async context manager so it can
# be used with "async with get_db() as db:"
@asynccontextmanager
async def get_db() -> AsyncGenerator[AsyncSession, None]: # session is convo with database
    """Async context manager that yields a database session.

    Automatically commits on success and rolls back on exception.
    Use as: ``async with get_db() as db: ...``

    Yields:
        An active AsyncSession bound to the connection pool.
    """ 
    # open a new database session
    # async with ensures session gets properly closed when done
    async with AsyncSessionLocal() as session: 
        try:
            # pause and hand session to the caller as "db"
            # caller's code runs during this pause
            yield session 
            await session.commit() # saves changes to database
        except Exception:
            await session.rollback()
            raise


async def init_db() -> None:
    """Create all tables defined in ORM models (for dev/testing only).

    In production, use Alembic migrations instead. This function exists
    so you can spin up a fresh test database without running migrations.
    """
    # engine.begin() opens connection and starts a transaction
    async with engine.begin() as conn:
        # scans every model that inherits from base, and creates
        # corresponding tables in database if it doesn't exist
        # existing tables left untouched
        await conn.run_sync(Base.metadata.create_all)
    # log that database tables have been set up
    logger.info("database.initialized")
