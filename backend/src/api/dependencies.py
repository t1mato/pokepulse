from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession

from src.database import AsyncSessionLocal


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that yields a database session per request.

    Usage in route functions::

        @router.get("/cards")
        async def list_cards(db: AsyncSession = Depends(get_db)):
            ...

    This is different from the context-manager `get_db()` in database.py:
    FastAPI's dependency injection manages the session lifecycle (commit on
    success, rollback on exception) through the generator protocol.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
