"""Pytest configuration and fixtures for the PokePulse backend test suite.

Test database strategy:
    We use a real PostgreSQL test database (pokepulse_test) rather than SQLite
    for two reasons:
      1. We use PostgreSQL-specific types (UUID, TIMESTAMPTZ) and extensions (pg_trgm)
      2. SQLite doesn't support WINDOW functions (used in get_trending_cards)

    Tests that require a DB connection are automatically skipped when postgres
    is unavailable (e.g. CI without a DB service).

    Each test function gets a fresh transaction that is ROLLED BACK after the
    test completes. This means tests are isolated without needing to truncate
    tables between runs.

Database setup:
    1. `docker-compose up -d` (starts local postgres from repo root)
    2. `make migrate` (creates pokepulse schema)
    3. Manually create pokepulse_test database:
       `docker exec -it pokepulse-db psql -U postgres -c "CREATE DATABASE pokepulse_test;"`
    4. `DATABASE_URL=...pokepulse_test make migrate`
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Set test environment variables BEFORE any app imports
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:password@localhost:5432/pokepulse_test",
)
os.environ.setdefault("DISCORD_BOT_TOKEN", "test-token")
os.environ.setdefault("DISCORD_APPLICATION_ID", "12345")


@pytest_asyncio.fixture(scope="session")
async def test_engine():
    """Create a shared async engine for the test session.

    Scope=session means this is created once and reused across all tests.
    The engine connects to pokepulse_test (a separate DB from production).
    """
    from src.database import Base
    import src.models  # noqa: F401 — registers all ORM models

    database_url = os.environ["DATABASE_URL"]
    engine = create_async_engine(database_url, echo=False)

    # Create all tables if they don't exist (idempotent)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        yield engine
    except Exception as e:
        pytest.skip(f"PostgreSQL unavailable: {e}")
    finally:
        await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine) -> AsyncGenerator[AsyncSession, None]:
    """Yield a database session that rolls back after each test.

    The SAVEPOINT + ROLLBACK pattern means each test runs in isolation:
    - All DB writes within the test are visible to subsequent queries in the same test
    - Nothing persists to the database after the test completes
    - No need to clean up test data

    This is called "nested transactions" or "transaction test isolation".
    """
    async_session = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with test_engine.connect() as connection:
        # Start a transaction that we'll roll back after the test
        await connection.begin()
        # Create a nested transaction (savepoint) for further isolation
        await connection.begin_nested()

        session = AsyncSession(bind=connection, expire_on_commit=False)

        try:
            yield session
        finally:
            await session.close()
            # Roll back the outer transaction — all test data is gone
            await connection.rollback()


@pytest_asyncio.fixture
async def db_session_no_rollback(test_engine) -> AsyncGenerator[AsyncSession, None]:
    """Session without rollback — for tests that need to verify persistence.

    Use sparingly. Caller is responsible for cleanup.
    """
    async_session = async_sessionmaker(
        bind=test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )
    async with async_session() as session:
        yield session
