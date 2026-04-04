# PokePulse Phase 1 — Data Pipeline Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the complete data ingestion pipeline — card catalog sync from pokemontcg.io, price snapshots stored in PostgreSQL, daily price aggregation, and a scheduler that keeps everything current.

**Architecture:** The Pokemon TCG API (pokemontcg.io) is the sole data source — it returns card metadata AND TCGPlayer market prices in a single API response, eliminating any scraping risk. Data flows into PostgreSQL via async SQLAlchemy, with APScheduler running price fetches on a 30-minute cadence and daily rollups at midnight UTC. All services run async to keep the single-process Railway deployment non-blocking.

**Tech Stack:** Python 3.11+, uv (package manager), SQLAlchemy 2.0 async, asyncpg, Alembic, httpx, APScheduler 3.x, Pydantic Settings, structlog, ruff, mypy, PostgreSQL (Supabase for prod / Docker for local dev)

> **Learning note:** Phase 1 is foundational — every other phase sits on top of this pipeline. The order matters: config → database → models → migration → scrapers → services → scheduler. Each layer depends on the one before it.

---

## Scope Note

This is **Phase 1 of 3**. Phases 2 (Discord bot) and 3 (ML forecasting) each get their own plan after this one is complete and verified. Do not start Phase 2 until `make seed` and `make dev` both pass end-to-end.

---

## File Map

```
pokepulse/
├── CLAUDE.md                              ← update with validated decisions
├── .env.example                           ← create
├── .gitignore                             ← create
├── Makefile                               ← create
├── docker-compose.yml                     ← create
├── docs/superpowers/specs/
│   └── 2026-04-03-pokepulse-design.md    ← create (design reference)
└── backend/
    ├── pyproject.toml                     ← create
    ├── alembic.ini                        ← create
    ├── alembic/
    │   ├── env.py                         ← create (async config)
    │   └── versions/                      ← alembic generates here
    └── src/
        ├── __init__.py
        ├── config.py                      ← create (Pydantic Settings)
        ├── database.py                    ← create (async engine + session)
        ├── models/
        │   ├── __init__.py
        │   ├── base.py                    ← create (DeclarativeBase)
        │   ├── card.py                    ← create (Card, CardSet)
        │   ├── price.py                   ← create (PriceSnapshot, PriceDaily, PriceForecast)
        │   ├── alert.py                   ← create (UserAlert)
        │   └── portfolio.py               ← create (PortfolioEntry)
        ├── scrapers/
        │   ├── __init__.py
        │   ├── base.py                    ← create (BaseScraper)
        │   └── pokemon_tcg.py             ← create (API client)
        ├── services/
        │   ├── __init__.py
        │   └── price_service.py           ← create (aggregation + 24h change)
        └── jobs/
            ├── __init__.py
            ├── scheduler.py               ← create (APScheduler setup)
            ├── scrape_prices.py           ← create (price fetch job)
            ├── sync_cards.py              ← create (card sync job)
            └── aggregate_prices.py        ← create (snapshot → daily rollup)
tests/
├── conftest.py                            ← create (fixtures)
├── test_scrapers/
│   ├── __init__.py
│   └── test_pokemon_tcg.py                ← create
├── test_services/
│   ├── __init__.py
│   └── test_price_service.py              ← create
└── fixtures/
    └── pokemon_tcg_response.json          ← create (saved API response)
```

---

## Task 1: Update CLAUDE.md + Create Root Config Files

> **What & Why:** Before writing any code, update CLAUDE.md to reflect the decisions made during brainstorming. This ensures future sessions (and future-you) have the right context. Then create the environment and tooling files that every subsequent step depends on.

**Files:**
- Modify: `CLAUDE.md`
- Create: `.env.example`
- Create: `.gitignore`
- Create: `docker-compose.yml`

- [ ] **Step 1: Update CLAUDE.md — add validated decisions section**

Open `CLAUDE.md` and add the following section directly after the project overview, before the Tech Stack table:

```markdown
## Validated Design Decisions (Updated 2026-04-03)

These decisions were made during brainstorming and override any conflicting guidance below:

| Decision | Choice | Rationale |
|---|---|---|
| **Target scope** | Phases 1–3 only | Web dashboard (Phase 4–5) is a stretch goal |
| **Primary data source** | pokemontcg.io API | API returns TCGPlayer prices directly — no scraping risk |
| **Secondary source** | eBay (optional, Phase 1+) | Adds real transaction prices for better ML signal |
| **Build order** | Data Pipeline First | Phase 1 must be complete before Phase 2 begins |
| **Launch commands** | /price, /track, /trending | These three must be polished before bot goes live |
| **Post-launch commands** | /portfolio, /forecast | Implement after launch commands are stable |

### scrapers/pokemon_tcg.py is the PRIMARY price source

The pokemontcg.io API response includes `tcgplayer.prices` for each card. This means
`pokemon_tcg.py` is NOT just a card metadata client — it IS the price scraper.
TCGPlayer scraping is NOT used (ToS risk, parser fragility).
```

- [ ] **Step 2: Create `.env.example`**

```bash
# Database
DATABASE_URL=postgresql+asyncpg://postgres:password@localhost:5432/pokepulse

# Supabase (production)
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_ANON_KEY=your-anon-key

# Discord Bot
DISCORD_BOT_TOKEN=your-bot-token
DISCORD_APPLICATION_ID=your-app-id

# Pokemon TCG API (optional — higher rate limits with key)
POKEMON_TCG_API_KEY=

# App settings
ENVIRONMENT=development
LOG_LEVEL=INFO
PRICE_SCRAPE_INTERVAL_MINUTES=30
CARD_SYNC_INTERVAL_HOURS=24
FORECAST_INTERVAL_HOURS=6
```

- [ ] **Step 3: Create `.gitignore`**

```
# Python
__pycache__/
*.py[cod]
*.pyo
.venv/
venv/
*.egg-info/
dist/
build/
.mypy_cache/
.ruff_cache/

# Environment
.env
.env.local
*.env

# Database
*.db
*.sqlite3

# Node
node_modules/
.next/

# Misc
.DS_Store
*.log
.superpowers/
```

- [ ] **Step 4: Create `docker-compose.yml`**

> **Why Docker Compose?** You need a local PostgreSQL instance for development and testing. Docker Compose spins one up with a single command without installing Postgres directly on your machine.

```yaml
version: "3.9"

services:
  db:
    image: postgres:15-alpine
    environment:
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: password
      POSTGRES_DB: pokepulse
    ports:
      - "5432:5432"
    volumes:
      - postgres_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U postgres"]
      interval: 5s
      timeout: 5s
      retries: 5

volumes:
  postgres_data:
```

- [ ] **Step 5: Commit**

```bash
git add CLAUDE.md .env.example .gitignore docker-compose.yml
git commit -m "chore: add root config files and update CLAUDE.md with validated decisions"
```

---

## Task 2: Backend Scaffolding — pyproject.toml + config.py

> **What & Why:** `pyproject.toml` is the modern Python project manifest — it declares dependencies, dev tools (ruff, mypy), and project metadata in one place. We use `uv` to manage it because it's significantly faster than pip. `config.py` uses Pydantic Settings to load all configuration from environment variables with type safety — this is the "no hardcoded values" rule from CLAUDE.md in practice.

**Files:**
- Create: `backend/pyproject.toml`
- Create: `backend/src/__init__.py`
- Create: `backend/src/config.py`
- Create: `tests/conftest.py`

- [ ] **Step 1: Create `backend/pyproject.toml`**

> **Key concept:** `[project.optional-dependencies]` separates dev tools from runtime deps. The `[tool.ruff]` and `[tool.mypy]` sections configure linters in the same file, so you don't need separate config files.

```toml
[project]
name = "pokepulse"
version = "0.1.0"
description = "Pokemon TCG market intelligence bot"
requires-python = ">=3.11"
dependencies = [
    # Discord bot
    "discord.py>=2.3.2",
    # Web API
    "fastapi>=0.111.0",
    "uvicorn[standard]>=0.29.0",
    # Database
    "sqlalchemy[asyncio]>=2.0.30",
    "asyncpg>=0.29.0",
    "alembic>=1.13.0",
    # HTTP client
    "httpx>=0.27.0",
    # Config
    "pydantic-settings>=2.2.0",
    # Scheduling
    "apscheduler>=3.10.4",
    # HTML parsing (for future eBay scraper)
    "beautifulsoup4>=4.12.0",
    "lxml>=5.2.0",
    # ML forecasting
    "prophet>=1.1.5",
    "statsmodels>=0.14.0",
    "matplotlib>=3.8.0",
    # Caching
    "cachetools>=5.3.0",
    # Logging
    "structlog>=24.1.0",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.2.0",
    "pytest-asyncio>=0.23.0",
    "pytest-cov>=5.0.0",
    "respx>=0.21.0",
    "ruff>=0.4.0",
    "mypy>=1.10.0",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.ruff]
line-length = 100
target-version = "py311"

[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B", "SIM"]
ignore = ["E501"]

[tool.mypy]
python_version = "3.11"
strict = true
ignore_missing_imports = true

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

- [ ] **Step 2: Install dependencies with uv**

```bash
cd /Users/timato/Documents/pokepulse/backend
uv venv
uv pip install -e ".[dev]"
```

Expected: Dependencies install without errors. You'll see a `.venv/` directory created.

- [ ] **Step 3: Create `backend/src/__init__.py`**

Empty file — marks the directory as a Python package.

```python
```

- [ ] **Step 4: Write the failing test for config**

Create `tests/conftest.py`:

```python
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def set_test_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set required environment variables for all tests."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://postgres:password@localhost:5432/pokepulse_test")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "test-token")
    monkeypatch.setenv("DISCORD_APPLICATION_ID", "12345")
```

Create `tests/__init__.py` (empty).

Then create `tests/test_config.py`:

```python
from __future__ import annotations

from src.config import Settings


def test_settings_load_from_env() -> None:
    settings = Settings()
    assert settings.database_url == "postgresql+asyncpg://postgres:password@localhost:5432/pokepulse_test"
    assert settings.discord_bot_token == "test-token"
    assert settings.price_scrape_interval_minutes == 30  # default value


def test_settings_has_sensible_defaults() -> None:
    settings = Settings()
    assert settings.environment == "development"
    assert settings.log_level == "INFO"
```

- [ ] **Step 5: Run the test to verify it fails**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_config.py -v
```

Expected: `ModuleNotFoundError: No module named 'src.config'`

- [ ] **Step 6: Create `backend/src/config.py`**

> **Key concept:** `BaseSettings` from pydantic-settings reads values from environment variables automatically. The field name `database_url` maps to the env var `DATABASE_URL` (case-insensitive). `env_file=".env"` makes it also read from a `.env` file — so you only need to copy `.env.example` to `.env` and fill in values. `@lru_cache` ensures the settings object is only constructed once per process.

```python
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables.

    All values can be overridden by setting the corresponding environment variable.
    For local development, copy .env.example to .env and fill in values.
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Database
    database_url: str

    # Supabase (optional in development)
    supabase_url: str = ""
    supabase_anon_key: str = ""

    # Discord
    discord_bot_token: str
    discord_application_id: str

    # Pokemon TCG API
    pokemon_tcg_api_key: str = ""

    # App settings
    environment: str = "development"
    log_level: str = "INFO"

    # Scheduler intervals
    price_scrape_interval_minutes: int = 30
    card_sync_interval_hours: int = 24
    forecast_interval_hours: int = 6

    # Scraper settings
    request_timeout_seconds: float = 30.0
    max_retries: int = 3
    retry_backoff_factor: float = 2.0

    # Alert settings
    max_alerts_per_user: int = 25
    alert_dm_cooldown_seconds: int = 300  # 5 minutes


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
```

- [ ] **Step 7: Run the test again to verify it passes**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_config.py -v
```

Expected:
```
PASSED tests/test_config.py::test_settings_load_from_env
PASSED tests/test_config.py::test_settings_has_sensible_defaults
```

- [ ] **Step 8: Commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/pyproject.toml backend/src/__init__.py backend/src/config.py tests/
git commit -m "feat: add backend scaffolding — pyproject.toml, config with Pydantic Settings, test fixtures"
```

---

## Task 3: Database Layer — async SQLAlchemy engine + session factory

> **What & Why:** `database.py` is the bridge between Python and PostgreSQL. We use SQLAlchemy 2.0's async engine with `asyncpg` as the driver. The key difference from "regular" SQLAlchemy is that every database call uses `await` — this lets the event loop handle other tasks (like Discord events) while waiting for the DB to respond, which is critical for a single-process deployment.

**Files:**
- Create: `backend/src/database.py`

- [ ] **Step 1: Write the failing test**

Create `tests/test_database.py`:

```python
from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_async_session, engine


@pytest.mark.asyncio
async def test_engine_is_configured() -> None:
    """Engine should use asyncpg dialect."""
    assert "asyncpg" in str(engine.url)


@pytest.mark.asyncio
async def test_get_async_session_yields_session() -> None:
    """get_async_session should yield an AsyncSession."""
    # Note: this won't actually connect to DB — just verifies the factory works
    async_gen = get_async_session()
    session = await async_gen.__anext__()
    assert isinstance(session, AsyncSession)
    await async_gen.aclose()
```

- [ ] **Step 2: Run to verify it fails**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_database.py -v
```

Expected: `ModuleNotFoundError: No module named 'src.database'`

- [ ] **Step 3: Create `backend/src/database.py`**

> **Key concept:** `create_async_engine` is the async version of SQLAlchemy's engine. `AsyncSession` is the async version of a Session. The `get_async_session` function is an async generator — FastAPI and the bot will call it as a dependency injection. `expire_on_commit=False` prevents SQLAlchemy from expiring objects after a commit, which would cause "lazy loading" errors in async code (there's no sync I/O allowed in async context).

```python
from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.config import get_settings

settings = get_settings()

engine = create_async_engine(
    settings.database_url,
    echo=settings.environment == "development",  # logs SQL in dev, not prod
    pool_pre_ping=True,  # check connection health before using from pool
    pool_size=5,
    max_overflow=10,
)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,  # critical for async — prevents lazy loading errors
    autocommit=False,
    autoflush=False,
)


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    """Async generator that yields a database session.

    Usage in FastAPI:
        async def route(db: AsyncSession = Depends(get_async_session)):
            ...

    Usage in bot/jobs:
        async with get_async_session() as session:
            ...

    The session is automatically closed when the context exits.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_database.py -v
```

Expected: Both tests pass. (No real DB connection is made — the engine is lazy.)

- [ ] **Step 5: Commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/src/database.py tests/test_database.py
git commit -m "feat: add async SQLAlchemy engine and session factory"
```

---

## Task 4: ORM Models

> **What & Why:** SQLAlchemy ORM models are Python classes that map to database tables. SQLAlchemy 2.0 uses the new `mapped_column()` style with full type annotations — this means mypy can catch type errors in your DB queries. We use UUID primary keys (instead of integers) because they're globally unique, which matters when you might have multiple services writing to the same tables.

**Files:**
- Create: `backend/src/models/__init__.py`
- Create: `backend/src/models/base.py`
- Create: `backend/src/models/card.py`
- Create: `backend/src/models/price.py`
- Create: `backend/src/models/alert.py`
- Create: `backend/src/models/portfolio.py`

- [ ] **Step 1: Create `backend/src/models/base.py`**

> **Key concept:** `DeclarativeBase` is the base class all models inherit from. `TimestampMixin` adds `created_at`/`updated_at` to every model automatically — this is the DRY pattern for timestamps. The `__tablename__` is derived from the class name automatically by SQLAlchemy.

```python
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """Base class for all ORM models."""
    pass


class TimestampMixin:
    """Adds created_at and updated_at to any model."""

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


def generate_uuid() -> str:
    """Generate a new UUID string for use as primary key."""
    return str(uuid.uuid4())
```

- [ ] **Step 2: Create `backend/src/models/card.py`**

```python
from __future__ import annotations

from sqlalchemy import ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.models.base import Base, TimestampMixin, generate_uuid


class CardSet(Base, TimestampMixin):
    """A Pokemon TCG expansion set (e.g., 'Obsidian Flames')."""

    __tablename__ = "card_sets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    series: Mapped[str | None] = mapped_column(String(255))
    release_date: Mapped[str | None] = mapped_column(String(20))  # ISO date string
    total_cards: Mapped[int | None] = mapped_column()
    set_code: Mapped[str | None] = mapped_column(String(20), unique=True)
    logo_url: Mapped[str | None] = mapped_column(Text)

    # Relationships
    cards: Mapped[list[Card]] = relationship("Card", back_populates="card_set")

    __table_args__ = (Index("ix_card_sets_set_code", "set_code"),)


class Card(Base, TimestampMixin):
    """A unique Pokemon TCG card (e.g., 'Charizard ex' from Obsidian Flames)."""

    __tablename__ = "cards"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    set_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("card_sets.id"))
    card_number: Mapped[str | None] = mapped_column(String(20))
    rarity: Mapped[str | None] = mapped_column(String(50))
    card_type: Mapped[str | None] = mapped_column(String(50))  # "Pokemon", "Trainer", "Energy"
    hp: Mapped[int | None] = mapped_column()
    image_url: Mapped[str | None] = mapped_column(Text)
    tcgplayer_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    pokemon_tcg_id: Mapped[str | None] = mapped_column(String(100), unique=True)

    # Relationships
    card_set: Mapped[CardSet | None] = relationship("CardSet", back_populates="cards")
    price_snapshots: Mapped[list] = relationship("PriceSnapshot", back_populates="card")
    price_forecasts: Mapped[list] = relationship("PriceForecast", back_populates="card")
    user_alerts: Mapped[list] = relationship("UserAlert", back_populates="card")
    portfolio_entries: Mapped[list] = relationship("PortfolioEntry", back_populates="card")

    __table_args__ = (
        Index("ix_cards_name", "name"),
        Index("ix_cards_set_id", "set_id"),
        Index("ix_cards_rarity", "rarity"),
        Index("ix_cards_pokemon_tcg_id", "pokemon_tcg_id"),
        # pg_trgm index for fuzzy search — created manually in migration
        # CREATE INDEX ix_cards_name_trgm ON cards USING gin (name gin_trgm_ops);
    )
```

- [ ] **Step 3: Create `backend/src/models/price.py`**

```python
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import DATE, DECIMAL, Index, String, UniqueConstraint
from sqlalchemy import DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.models.base import Base, TimestampMixin, generate_uuid


class PriceSnapshot(Base):
    """One price reading for a card from one source at a specific time.

    These are raw readings — aggregated into PriceDaily by the nightly job.
    The primary query pattern is: card_id + source + scraped_at DESC.
    """

    __tablename__ = "price_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    card_id: Mapped[str] = mapped_column(String(36), ForeignKey("cards.id"), nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False)  # "pokemontcg", "ebay"
    condition: Mapped[str] = mapped_column(String(30), default="near_mint")
    price_market: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    price_low: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    price_mid: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    price_high: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    scraped_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    card: Mapped = relationship("Card", back_populates="price_snapshots")

    __table_args__ = (
        Index("ix_price_snapshots_card_source_time", "card_id", "source", "scraped_at"),
        Index("ix_price_snapshots_scraped_at", "scraped_at"),
    )


class PriceDaily(Base, TimestampMixin):
    """OHLCV-style daily price summary for a card, aggregated from PriceSnapshot.

    One row per card + source + condition + date.
    Used for charting and ML training (much faster to query than raw snapshots).
    """

    __tablename__ = "price_daily"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    card_id: Mapped[str] = mapped_column(String(36), ForeignKey("cards.id"), nullable=False)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    condition: Mapped[str] = mapped_column(String(30), default="near_mint")
    date: Mapped[date] = mapped_column(DATE, nullable=False)
    price_open: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    price_close: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    price_high: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    price_low: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    price_avg: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    volume: Mapped[int] = mapped_column(default=0)

    __table_args__ = (
        UniqueConstraint("card_id", "source", "condition", "date", name="uq_price_daily"),
        Index("ix_price_daily_card_date", "card_id", "date"),
    )


class PriceForecast(Base):
    """ML model prediction for a card's price on a future date."""

    __tablename__ = "price_forecasts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    card_id: Mapped[str] = mapped_column(String(36), ForeignKey("cards.id"), nullable=False)
    model_type: Mapped[str] = mapped_column(String(30), nullable=False)  # "prophet" or "arima"
    forecast_date: Mapped[date] = mapped_column(DATE, nullable=False)
    predicted_price: Mapped[Decimal] = mapped_column(DECIMAL(10, 2), nullable=False)
    lower_bound: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    upper_bound: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    confidence: Mapped[Decimal | None] = mapped_column(DECIMAL(5, 4))
    generated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    card: Mapped = relationship("Card", back_populates="price_forecasts")

    __table_args__ = (
        Index("ix_price_forecasts_card_date", "card_id", "forecast_date"),
    )
```

- [ ] **Step 4: Create `backend/src/models/alert.py`**

```python
from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String
from sqlalchemy import DECIMAL
from sqlalchemy.orm import Mapped, mapped_column, relationship
from decimal import Decimal

from src.models.base import Base, TimestampMixin, generate_uuid


class UserAlert(Base, TimestampMixin):
    """A user's subscription to price movement alerts for a specific card.

    alert_type options:
    - "price_drop": triggers when price drops more than 5%
    - "price_spike": triggers when price spikes more than 10%
    - "below_threshold": triggers when price drops below `threshold`
    - "above_threshold": triggers when price rises above `threshold`
    - "anomaly": triggers when ML model detects unusual movement
    """

    __tablename__ = "user_alerts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    discord_user_id: Mapped[str] = mapped_column(String(50), nullable=False)
    card_id: Mapped[str] = mapped_column(String(36), ForeignKey("cards.id"), nullable=False)
    alert_type: Mapped[str] = mapped_column(String(30), nullable=False)
    threshold: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_triggered: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    card: Mapped = relationship("Card", back_populates="user_alerts")

    __table_args__ = (
        Index("ix_user_alerts_discord_user", "discord_user_id"),
        Index("ix_user_alerts_card", "card_id"),
        Index("ix_user_alerts_active", "is_active"),
    )
```

- [ ] **Step 5: Create `backend/src/models/portfolio.py`**

```python
from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import DATE, DECIMAL, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.models.base import Base, TimestampMixin, generate_uuid


class PortfolioEntry(Base, TimestampMixin):
    """A card in a user's portfolio, with purchase details."""

    __tablename__ = "portfolio_entries"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    discord_user_id: Mapped[str] = mapped_column(String(50), nullable=False)
    card_id: Mapped[str] = mapped_column(String(36), ForeignKey("cards.id"), nullable=False)
    quantity: Mapped[int] = mapped_column(default=1)
    purchase_price: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2))
    purchase_date: Mapped[date | None] = mapped_column(DATE)
    condition: Mapped[str] = mapped_column(String(30), default="near_mint")
    notes: Mapped[str | None] = mapped_column(Text)

    card: Mapped = relationship("Card", back_populates="portfolio_entries")

    __table_args__ = (Index("ix_portfolio_entries_discord_user", "discord_user_id"),)
```

- [ ] **Step 6: Create `backend/src/models/__init__.py`**

> This import ensures all models are registered with Base's metadata before Alembic runs. Without this, Alembic won't see the tables.

```python
from __future__ import annotations

from src.models.base import Base
from src.models.card import Card, CardSet
from src.models.price import PriceForecast, PriceDaily, PriceSnapshot
from src.models.alert import UserAlert
from src.models.portfolio import PortfolioEntry

__all__ = [
    "Base",
    "Card",
    "CardSet",
    "PriceForecast",
    "PriceDaily",
    "PriceSnapshot",
    "UserAlert",
    "PortfolioEntry",
]
```

- [ ] **Step 7: Write and run model tests**

Create `tests/test_models.py`:

```python
from __future__ import annotations

from decimal import Decimal

from src.models.card import Card, CardSet
from src.models.price import PriceSnapshot, PriceDaily, PriceForecast
from src.models.alert import UserAlert
from src.models.portfolio import PortfolioEntry
from src.models.base import generate_uuid


def test_card_set_creation() -> None:
    cs = CardSet(name="Obsidian Flames", set_code="sv3")
    assert cs.name == "Obsidian Flames"
    assert cs.set_code == "sv3"


def test_card_creation() -> None:
    card = Card(name="Charizard ex", card_type="Pokemon", hp=330)
    assert card.name == "Charizard ex"
    assert card.hp == 330


def test_price_snapshot_defaults() -> None:
    from datetime import datetime, timezone
    snap = PriceSnapshot(
        card_id="test-uuid",
        source="pokemontcg",
        price_market=Decimal("28.45"),
        scraped_at=datetime.now(tz=timezone.utc),
    )
    assert snap.condition == "near_mint"
    assert snap.currency == "USD"


def test_user_alert_defaults() -> None:
    alert = UserAlert(
        discord_user_id="123456789",
        card_id="test-uuid",
        alert_type="below_threshold",
        threshold=Decimal("20.00"),
    )
    assert alert.is_active is True


def test_generate_uuid_is_unique() -> None:
    assert generate_uuid() != generate_uuid()
```

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_models.py -v
```

Expected: All 5 tests pass.

- [ ] **Step 8: Commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/src/models/ tests/test_models.py
git commit -m "feat: add SQLAlchemy ORM models — Card, CardSet, PriceSnapshot, PriceDaily, PriceForecast, UserAlert, PortfolioEntry"
```

---

## Task 5: Alembic Setup + Initial Migration

> **What & Why:** Alembic is SQLAlchemy's migration tool — it tracks your DB schema changes in version files so you can evolve the schema over time without manually running SQL. The async setup is more complex than sync because Alembic's default runner is synchronous, but we need it to use our async engine. The special `run_migrations_online` function in `env.py` bridges this gap.

**Files:**
- Create: `backend/alembic.ini`
- Create: `backend/alembic/env.py`
- Create: `backend/alembic/script.py.mako`
- Generate: `backend/alembic/versions/<hash>_initial_schema.py`

- [ ] **Step 1: Initialize alembic**

```bash
cd /Users/timato/Documents/pokepulse/backend
alembic init alembic
```

Expected: Creates `alembic/` directory with `env.py`, `script.py.mako`, and `versions/`.

- [ ] **Step 2: Update `backend/alembic.ini`**

Change line 3 (`sqlalchemy.url`) to use an env var:

```ini
# Original line:
# sqlalchemy.url = driver://user:pass@localhost/dbname

# Replace with (leave everything else as-is):
sqlalchemy.url =
```

> The actual URL comes from `env.py` — we don't hardcode it in `alembic.ini`.

- [ ] **Step 3: Replace `backend/alembic/env.py` with async version**

> **Key concept:** Alembic's default `env.py` is sync. For async engines, we wrap the migration in `asyncio.run()` and use `run_sync()` to call the blocking Alembic internals from within the async context. This is the standard pattern for async Alembic.

```python
from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

# Import all models so their metadata is registered
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from src.config import get_settings
from src.models import Base  # noqa: F401 — imports all models

config = context.config
settings = get_settings()

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations without a live DB connection (generates SQL script)."""
    url = settings.database_url
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection):  # type: ignore[no-untyped-def]
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Create async engine and run migrations through a sync bridge."""
    engine = create_async_engine(settings.database_url)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
```

- [ ] **Step 4: Start local PostgreSQL**

```bash
cd /Users/timato/Documents/pokepulse
docker compose up -d db
```

Expected:
```
[+] Running 1/1
 ✔ Container pokepulse-db-1  Started
```

Wait 5 seconds for the DB to be ready.

- [ ] **Step 5: Copy `.env.example` to `.env` for local dev**

```bash
cd /Users/timato/Documents/pokepulse
cp .env.example .env
```

Edit `.env` — the DATABASE_URL line should already be correct for Docker:
```
DATABASE_URL=postgresql+asyncpg://postgres:password@localhost:5432/pokepulse
```

Leave other values as-is for now (bot and Supabase creds not needed for Phase 1).

- [ ] **Step 6: Generate the initial migration**

```bash
cd /Users/timato/Documents/pokepulse/backend
alembic revision --autogenerate -m "initial_schema"
```

Expected: Creates `alembic/versions/<hash>_initial_schema.py` with `op.create_table()` calls for all 7 tables.

Open the file and verify all 7 tables are present: `card_sets`, `cards`, `price_snapshots`, `price_daily`, `price_forecasts`, `user_alerts`, `portfolio_entries`.

- [ ] **Step 7: Add pg_trgm extension to the migration**

Open the generated migration file and add at the top of `upgrade()`:

```python
def upgrade() -> None:
    # Enable pg_trgm for fuzzy card name search
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    # Add trigram index for fuzzy card name matching
    op.execute("CREATE INDEX ix_cards_name_trgm ON cards USING gin (name gin_trgm_ops)")

    # ... rest of the generated upgrade() code ...
```

And in `downgrade()`:
```python
def downgrade() -> None:
    # ... existing downgrade code ...
    op.execute("DROP INDEX IF EXISTS ix_cards_name_trgm")
```

- [ ] **Step 8: Run the migration**

```bash
cd /Users/timato/Documents/pokepulse/backend
alembic upgrade head
```

Expected:
```
INFO  [alembic.runtime.migration] Running upgrade  -> <hash>, initial_schema
```

- [ ] **Step 9: Verify the schema**

```bash
docker exec -it pokepulse-db-1 psql -U postgres -d pokepulse -c "\dt"
```

Expected: 7 tables listed — `alembic_version`, `card_sets`, `cards`, `portfolio_entries`, `price_daily`, `price_forecasts`, `price_snapshots`, `user_alerts`.

- [ ] **Step 10: Commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/alembic.ini backend/alembic/
git commit -m "feat: add Alembic async migration config and initial schema with pg_trgm"
```

---

## Task 6: Makefile

> **What & Why:** A Makefile gives you short, memorable commands for all common operations. `make dev` is easier than remembering the full Docker + uvicorn invocation. New contributors (or future-you) can see all available commands in one place.

**Files:**
- Create: `Makefile`

- [ ] **Step 1: Create `Makefile`**

```makefile
.PHONY: dev test lint format typecheck migrate seed clean docker-up docker-down

# Start local Docker DB
docker-up:
	docker compose up -d db
	@echo "Waiting for DB to be ready..."
	@sleep 3

# Stop local Docker DB
docker-down:
	docker compose down

# Run DB migrations
migrate:
	cd backend && alembic upgrade head

# Run DB migrations (rollback one)
migrate-down:
	cd backend && alembic downgrade -1

# Seed card catalog from Pokemon TCG API
seed:
	cd backend && python scripts/seed_cards.py

# Run all backend tests
test:
	cd backend && python -m pytest ../tests/ -v --cov=src --cov-report=term-missing

# Lint with ruff
lint:
	cd backend && ruff check src/ ../tests/

# Auto-fix lint issues
format:
	cd backend && ruff check --fix src/ ../tests/ && ruff format src/ ../tests/

# Type check with mypy
typecheck:
	cd backend && mypy src/

# Start the full backend (bot + API + scheduler)
dev: docker-up migrate
	cd backend && python -m src.bot.main

# Remove Python cache files
clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -name "*.pyc" -delete 2>/dev/null || true
```

- [ ] **Step 2: Verify make test works**

```bash
cd /Users/timato/Documents/pokepulse
make test
```

Expected: All existing tests pass.

- [ ] **Step 3: Commit**

```bash
git add Makefile
git commit -m "chore: add Makefile with dev, test, lint, migrate, seed targets"
```

---

## Task 7: BaseScraper

> **What & Why:** `BaseScraper` is the foundation for all data fetchers. It encapsulates retry logic, rate limiting, and structured logging so every scraper gets those features for free. The `tenacity` retry library handles exponential backoff. The rate limiter ensures we don't hammer any API.

**Files:**
- Create: `backend/src/scrapers/__init__.py`
- Create: `backend/src/scrapers/base.py`
- Create: `tests/test_scrapers/__init__.py`
- Create: `tests/test_scrapers/test_base_scraper.py`

- [ ] **Step 1: Create `backend/src/scrapers/__init__.py`** (empty)

- [ ] **Step 2: Write the failing test**

Create `tests/test_scrapers/__init__.py` (empty).

Create `tests/test_scrapers/test_base_scraper.py`:

```python
from __future__ import annotations

import pytest
import respx
import httpx

from src.scrapers.base import BaseScraper, RateLimitExceeded, ScraperError


class ConcreteTestScraper(BaseScraper):
    """Minimal concrete subclass for testing."""
    source_name = "test"


@pytest.mark.asyncio
async def test_get_success() -> None:
    """BaseScraper.get() should return parsed JSON on 200."""
    scraper = ConcreteTestScraper(requests_per_second=10.0)
    with respx.mock:
        respx.get("https://api.example.com/data").mock(
            return_value=httpx.Response(200, json={"key": "value"})
        )
        result = await scraper.get("https://api.example.com/data")
    assert result == {"key": "value"}
    await scraper.close()


@pytest.mark.asyncio
async def test_get_raises_on_404() -> None:
    """BaseScraper.get() should raise ScraperError on 4xx."""
    scraper = ConcreteTestScraper(requests_per_second=10.0)
    with respx.mock:
        respx.get("https://api.example.com/missing").mock(
            return_value=httpx.Response(404, json={"error": "not found"})
        )
        with pytest.raises(ScraperError, match="HTTP 404"):
            await scraper.get("https://api.example.com/missing")
    await scraper.close()


@pytest.mark.asyncio
async def test_context_manager() -> None:
    """BaseScraper should work as an async context manager."""
    async with ConcreteTestScraper(requests_per_second=10.0) as scraper:
        assert scraper._client is not None
```

- [ ] **Step 3: Run to verify failure**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_scrapers/test_base_scraper.py -v
```

Expected: `ModuleNotFoundError: No module named 'src.scrapers.base'`

- [ ] **Step 4: Create `backend/src/scrapers/base.py`**

> **Key concept:** `asyncio.Semaphore` is an async rate limiter — it allows at most N concurrent operations. Combined with a per-request delay, this keeps us polite to external APIs. `tenacity` provides retry with exponential backoff in a clean decorator-style API.

```python
from __future__ import annotations

import asyncio
import time
from abc import ABC, abstractmethod
from typing import Any

import httpx
import structlog

logger = structlog.get_logger(__name__)


class ScraperError(Exception):
    """Raised when a scraper encounters an unrecoverable error."""
    pass


class RateLimitExceeded(ScraperError):
    """Raised when a scraper hits a rate limit (HTTP 429)."""
    pass


class BaseScraper(ABC):
    """Abstract base class for all data scrapers.

    Provides:
    - Async HTTP client with configurable timeout
    - Rate limiting via semaphore + minimum delay between requests
    - Exponential backoff retry on transient failures
    - Structured logging with source context

    Args:
        requests_per_second: Maximum request rate. Default 0.5 (1 req/2 sec).
        max_retries: Maximum retry attempts on 5xx errors. Default 3.
    """

    source_name: str = "unknown"  # override in subclass

    def __init__(
        self,
        requests_per_second: float = 0.5,
        max_retries: int = 3,
    ) -> None:
        self._requests_per_second = requests_per_second
        self._min_interval = 1.0 / requests_per_second
        self._max_retries = max_retries
        self._last_request_time = 0.0
        self._client: httpx.AsyncClient | None = None
        self._log = logger.bind(scraper=self.source_name)

    async def _ensure_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(30.0),
                headers={
                    "User-Agent": "PokePulse/1.0 (pokemon-tcg-price-tracker; contact: github.com/pokepulse)",
                    "Accept": "application/json",
                },
                follow_redirects=True,
            )
        return self._client

    async def _rate_limit(self) -> None:
        """Enforce minimum delay between requests."""
        now = time.monotonic()
        elapsed = now - self._last_request_time
        if elapsed < self._min_interval:
            await asyncio.sleep(self._min_interval - elapsed)
        self._last_request_time = time.monotonic()

    async def get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        """Make a GET request with rate limiting and retry.

        Args:
            url: The URL to fetch.
            params: Optional query parameters.

        Returns:
            Parsed JSON response body.

        Raises:
            RateLimitExceeded: On HTTP 429.
            ScraperError: On HTTP 4xx/5xx after retries exhausted.
        """
        client = await self._ensure_client()
        last_error: Exception | None = None

        for attempt in range(self._max_retries):
            await self._rate_limit()
            try:
                self._log.debug("fetching", url=url, attempt=attempt + 1)
                response = await client.get(url, params=params)

                if response.status_code == 429:
                    retry_after = float(response.headers.get("Retry-After", 60))
                    self._log.warning("rate limited", retry_after=retry_after)
                    raise RateLimitExceeded(f"Rate limited — retry after {retry_after}s")

                if response.status_code >= 500:
                    backoff = 2.0 ** attempt
                    self._log.warning("server error, retrying", status=response.status_code, backoff=backoff)
                    last_error = ScraperError(f"HTTP {response.status_code}")
                    await asyncio.sleep(backoff)
                    continue

                if response.status_code >= 400:
                    raise ScraperError(f"HTTP {response.status_code}: {url}")

                return response.json()

            except (httpx.ConnectError, httpx.TimeoutException) as e:
                backoff = 2.0 ** attempt
                self._log.warning("connection error, retrying", error=str(e), backoff=backoff)
                last_error = ScraperError(f"Connection error: {e}")
                await asyncio.sleep(backoff)

        raise last_error or ScraperError(f"Max retries exceeded for {url}")

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> BaseScraper:
        await self._ensure_client()
        return self

    async def __aexit__(self, *args: Any) -> None:
        await self.close()
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_scrapers/test_base_scraper.py -v
```

Expected: All 3 tests pass.

- [ ] **Step 6: Commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/src/scrapers/ tests/test_scrapers/
git commit -m "feat: add BaseScraper with rate limiting, retry, and structured logging"
```

---

## Task 8: Pokemon TCG API Client (primary price source)

> **What & Why:** `pokemon_tcg.py` is the most important file in Phase 1 — it fetches both card metadata and prices from a single API endpoint. The pokemontcg.io API returns a `tcgplayer.prices` object inside each card response; we extract that to populate `price_snapshots`. This is the "no scraping" strategy that keeps the project maintainable.

**Files:**
- Create: `backend/src/scrapers/pokemon_tcg.py`
- Create: `tests/fixtures/pokemon_tcg_response.json`
- Create: `tests/test_scrapers/test_pokemon_tcg.py`

- [ ] **Step 1: Create the fixture file**

Create `tests/fixtures/__init__.py` (empty).

Create `tests/fixtures/pokemon_tcg_response.json` with a real API response sample:

```json
{
  "data": [
    {
      "id": "sv3-125",
      "name": "Charizard ex",
      "supertype": "Pokémon",
      "hp": "330",
      "number": "125",
      "rarity": "Double Rare",
      "set": {
        "id": "sv3",
        "name": "Obsidian Flames",
        "series": "Scarlet & Violet",
        "releaseDate": "2023/08/11",
        "total": 197,
        "printedTotal": 197
      },
      "images": {
        "small": "https://images.pokemontcg.io/sv3/125.png",
        "large": "https://images.pokemontcg.io/sv3/125_hires.png"
      },
      "tcgplayer": {
        "url": "https://www.tcgplayer.com/product/507127",
        "updatedAt": "2024/01/15",
        "prices": {
          "holofoil": {
            "low": 22.99,
            "mid": 27.50,
            "high": 45.00,
            "market": 28.45,
            "directLow": 24.99
          }
        }
      }
    }
  ],
  "page": 1,
  "pageSize": 250,
  "count": 1,
  "totalCount": 1
}
```

- [ ] **Step 2: Write the failing test**

Create `tests/test_scrapers/test_pokemon_tcg.py`:

```python
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import respx
import httpx

from src.scrapers.pokemon_tcg import PokemonTCGScraper, CardData, PriceData

FIXTURES_DIR = Path(__file__).parent.parent / "fixtures"


def load_fixture(filename: str) -> dict:
    return json.loads((FIXTURES_DIR / filename).read_text())


@pytest.mark.asyncio
async def test_fetch_cards_page_returns_card_data() -> None:
    """fetch_cards_page should parse API response into CardData objects."""
    fixture = load_fixture("pokemon_tcg_response.json")
    scraper = PokemonTCGScraper()
    with respx.mock:
        respx.get("https://api.pokemontcg.io/v2/cards").mock(
            return_value=httpx.Response(200, json=fixture)
        )
        cards, total = await scraper.fetch_cards_page(page=1)

    assert len(cards) == 1
    assert total == 1
    card = cards[0]
    assert card.pokemon_tcg_id == "sv3-125"
    assert card.name == "Charizard ex"
    assert card.hp == 330
    assert card.set_code == "sv3"
    await scraper.close()


@pytest.mark.asyncio
async def test_fetch_cards_page_extracts_prices() -> None:
    """fetch_cards_page should extract TCGPlayer prices into PriceData."""
    fixture = load_fixture("pokemon_tcg_response.json")
    scraper = PokemonTCGScraper()
    with respx.mock:
        respx.get("https://api.pokemontcg.io/v2/cards").mock(
            return_value=httpx.Response(200, json=fixture)
        )
        cards, _ = await scraper.fetch_cards_page(page=1)

    card = cards[0]
    assert card.price is not None
    assert card.price.price_market == 28.45
    assert card.price.price_low == 22.99
    assert card.price.price_high == 45.00
    assert card.price.source == "pokemontcg"
    await scraper.close()


@pytest.mark.asyncio
async def test_fetch_cards_page_handles_missing_prices() -> None:
    """Cards without tcgplayer data should still parse, price should be None."""
    fixture = load_fixture("pokemon_tcg_response.json")
    # Remove tcgplayer data
    fixture["data"][0].pop("tcgplayer")
    scraper = PokemonTCGScraper()
    with respx.mock:
        respx.get("https://api.pokemontcg.io/v2/cards").mock(
            return_value=httpx.Response(200, json=fixture)
        )
        cards, _ = await scraper.fetch_cards_page(page=1)

    assert cards[0].price is None
    await scraper.close()
```

- [ ] **Step 3: Run to verify failure**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_scrapers/test_pokemon_tcg.py -v
```

Expected: `ModuleNotFoundError: No module named 'src.scrapers.pokemon_tcg'`

- [ ] **Step 4: Create `backend/src/scrapers/pokemon_tcg.py`**

> **Key concept:** `CardData` and `PriceData` are plain dataclasses — pure data containers with no DB logic. The scraper's job is to convert raw API JSON into these clean Python objects. The service layer then converts those into SQLAlchemy model instances. This separation keeps scrapers testable without a database.

```python
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import structlog

from src.scrapers.base import BaseScraper

logger = structlog.get_logger(__name__)

POKEMON_TCG_API_BASE = "https://api.pokemontcg.io/v2"
PAGE_SIZE = 250  # max allowed by the API


@dataclass
class PriceData:
    """Price information extracted from a card's tcgplayer data."""

    source: str = "pokemontcg"
    condition: str = "near_mint"
    price_market: float | None = None
    price_low: float | None = None
    price_mid: float | None = None
    price_high: float | None = None
    scraped_at: datetime = field(default_factory=lambda: datetime.now(tz=timezone.utc))


@dataclass
class CardSetData:
    """Card set information extracted from API response."""

    set_id: str
    name: str
    series: str | None = None
    release_date: str | None = None
    total_cards: int | None = None
    set_code: str | None = None


@dataclass
class CardData:
    """Card metadata + prices extracted from pokemontcg.io API."""

    pokemon_tcg_id: str
    name: str
    set_code: str | None = None
    card_number: str | None = None
    rarity: str | None = None
    card_type: str | None = None  # "Pokémon", "Trainer", "Energy"
    hp: int | None = None
    image_url: str | None = None
    tcgplayer_url: str | None = None
    set_data: CardSetData | None = None
    price: PriceData | None = None


class PokemonTCGScraper(BaseScraper):
    """Client for the pokemontcg.io API.

    Fetches card metadata and TCGPlayer prices in a single API call.
    Rate limit: 1000 requests/day on the free tier.
    With pageSize=250, a full catalog sync uses ~75 requests.
    """

    source_name = "pokemontcg"

    def __init__(self, api_key: str = "") -> None:
        super().__init__(requests_per_second=0.5)  # 2 seconds between requests
        self._api_key = api_key
        self._log = logger.bind(scraper=self.source_name)

    async def _ensure_client(self):  # type: ignore[override]
        """Override to add API key header if provided."""
        client = await super()._ensure_client()
        if self._api_key and self._client is not None:
            self._client.headers["X-Api-Key"] = self._api_key
        return client

    def _extract_price(self, tcgplayer_data: dict[str, Any]) -> PriceData | None:
        """Extract price from the tcgplayer.prices dict.

        The API returns prices by finish type: "holofoil", "normal", "reverseHolofoil".
        We prefer holofoil > normal > reverseHolofoil for the market price.
        """
        prices = tcgplayer_data.get("prices", {})
        if not prices:
            return None

        # Prefer holofoil prices, then normal, then any available
        price_data = prices.get("holofoil") or prices.get("normal") or next(iter(prices.values()), None)
        if not price_data:
            return None

        return PriceData(
            source="pokemontcg",
            price_market=price_data.get("market"),
            price_low=price_data.get("low"),
            price_mid=price_data.get("mid"),
            price_high=price_data.get("high"),
        )

    def _parse_card(self, raw: dict[str, Any]) -> CardData:
        """Parse a single card entry from the API response."""
        set_raw = raw.get("set", {})
        hp_str = raw.get("hp")

        card = CardData(
            pokemon_tcg_id=raw["id"],
            name=raw["name"],
            card_number=raw.get("number"),
            rarity=raw.get("rarity"),
            card_type=raw.get("supertype"),
            hp=int(hp_str) if hp_str and hp_str.isdigit() else None,
            image_url=raw.get("images", {}).get("small"),
            set_code=set_raw.get("id"),
            set_data=CardSetData(
                set_id=set_raw.get("id", ""),
                name=set_raw.get("name", ""),
                series=set_raw.get("series"),
                release_date=set_raw.get("releaseDate"),
                total_cards=set_raw.get("total"),
                set_code=set_raw.get("id"),
            ) if set_raw else None,
        )

        if "tcgplayer" in raw:
            card.tcgplayer_url = raw["tcgplayer"].get("url")
            card.price = self._extract_price(raw["tcgplayer"])

        return card

    async def fetch_cards_page(self, page: int = 1) -> tuple[list[CardData], int]:
        """Fetch one page of cards from the API.

        Args:
            page: Page number (1-indexed).

        Returns:
            Tuple of (cards list, total card count).
        """
        params = {"pageSize": PAGE_SIZE, "page": page}
        self._log.info("fetching cards page", page=page)

        data = await self.get(f"{POKEMON_TCG_API_BASE}/cards", params=params)
        cards = [self._parse_card(raw) for raw in data.get("data", [])]
        total_count = data.get("totalCount", 0)

        self._log.info("fetched cards page", page=page, count=len(cards), total=total_count)
        return cards, total_count

    async def fetch_all_cards(self) -> list[CardData]:
        """Fetch all cards from the API, paginating automatically.

        Logs progress as it goes. With ~18,000 cards and pageSize=250,
        this makes ~72 requests (~145 seconds at 0.5 req/s).
        """
        all_cards: list[CardData] = []
        page = 1

        while True:
            cards, total = await self.fetch_cards_page(page)
            all_cards.extend(cards)
            self._log.info("sync progress", synced=len(all_cards), total=total)

            if len(all_cards) >= total:
                break
            page += 1

        return all_cards
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_scrapers/test_pokemon_tcg.py -v
```

Expected: All 3 tests pass.

- [ ] **Step 6: Commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/src/scrapers/pokemon_tcg.py tests/test_scrapers/test_pokemon_tcg.py tests/fixtures/
git commit -m "feat: add PokemonTCGScraper — primary price source via pokemontcg.io API"
```

---

## Task 9: Price Service

> **What & Why:** `price_service.py` is the business logic layer between raw price data and the bot/API. It handles: (1) upserting price snapshots, (2) computing 24h price change (which powers /trending), and (3) aggregating snapshots into daily OHLCV rows. This separation keeps business logic out of scrapers and jobs.

**Files:**
- Create: `backend/src/services/__init__.py`
- Create: `backend/src/services/price_service.py`
- Create: `tests/test_services/__init__.py`
- Create: `tests/test_services/test_price_service.py`

- [ ] **Step 1: Create `backend/src/services/__init__.py`** (empty)

- [ ] **Step 2: Write the failing tests**

Create `tests/test_services/__init__.py` (empty).

Create `tests/test_services/test_price_service.py`:

```python
from __future__ import annotations

from datetime import datetime, timezone, timedelta
from decimal import Decimal

import pytest

from src.services.price_service import compute_price_change, PriceChange


def test_compute_price_change_increase() -> None:
    """Should return positive change when price increased."""
    change = compute_price_change(
        current_price=Decimal("30.00"),
        previous_price=Decimal("25.00"),
    )
    assert change.amount == Decimal("5.00")
    assert change.percent == pytest.approx(20.0)
    assert change.direction == "up"


def test_compute_price_change_decrease() -> None:
    """Should return negative change when price decreased."""
    change = compute_price_change(
        current_price=Decimal("20.00"),
        previous_price=Decimal("25.00"),
    )
    assert change.amount == Decimal("-5.00")
    assert change.percent == pytest.approx(-20.0)
    assert change.direction == "down"


def test_compute_price_change_stable() -> None:
    """Should return stable when change is < 1%."""
    change = compute_price_change(
        current_price=Decimal("25.10"),
        previous_price=Decimal("25.00"),
    )
    assert change.direction == "stable"


def test_compute_price_change_with_none_previous() -> None:
    """Should return stable direction when no previous price exists."""
    change = compute_price_change(
        current_price=Decimal("25.00"),
        previous_price=None,
    )
    assert change.direction == "stable"
    assert change.amount == Decimal("0")
```

- [ ] **Step 3: Run to verify failure**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_services/test_price_service.py -v
```

Expected: `ModuleNotFoundError: No module named 'src.services.price_service'`

- [ ] **Step 4: Create `backend/src/services/price_service.py`**

```python
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Literal

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.price import PriceDaily, PriceSnapshot
from src.scrapers.pokemon_tcg import PriceData

logger = structlog.get_logger(__name__)


@dataclass
class PriceChange:
    """Result of comparing two prices."""

    amount: Decimal
    percent: float
    direction: Literal["up", "down", "stable"]


def compute_price_change(
    current_price: Decimal,
    previous_price: Decimal | None,
    stable_threshold_percent: float = 1.0,
) -> PriceChange:
    """Calculate the change between two prices.

    Args:
        current_price: The latest price.
        previous_price: The earlier price to compare against. None = no history.
        stable_threshold_percent: % change below which we consider "stable". Default 1%.

    Returns:
        PriceChange with amount, percent, and direction.
    """
    if previous_price is None or previous_price == 0:
        return PriceChange(amount=Decimal("0"), percent=0.0, direction="stable")

    amount = current_price - previous_price
    percent = float(amount / previous_price * 100)

    if abs(percent) < stable_threshold_percent:
        direction: Literal["up", "down", "stable"] = "stable"
    elif percent > 0:
        direction = "up"
    else:
        direction = "down"

    return PriceChange(amount=amount, percent=percent, direction=direction)


async def save_price_snapshot(
    session: AsyncSession,
    card_id: str,
    price_data: PriceData,
) -> PriceSnapshot:
    """Persist a single price snapshot to the database.

    Args:
        session: Active async database session.
        card_id: The internal card UUID.
        price_data: Price data from a scraper.

    Returns:
        The created PriceSnapshot instance.
    """
    snapshot = PriceSnapshot(
        card_id=card_id,
        source=price_data.source,
        condition=price_data.condition,
        price_market=Decimal(str(price_data.price_market)) if price_data.price_market else None,
        price_low=Decimal(str(price_data.price_low)) if price_data.price_low else None,
        price_mid=Decimal(str(price_data.price_mid)) if price_data.price_mid else None,
        price_high=Decimal(str(price_data.price_high)) if price_data.price_high else None,
        scraped_at=price_data.scraped_at,
    )
    session.add(snapshot)
    logger.debug("saved price snapshot", card_id=card_id, source=price_data.source, market=price_data.price_market)
    return snapshot


async def get_latest_price(
    session: AsyncSession,
    card_id: str,
    source: str = "pokemontcg",
    condition: str = "near_mint",
) -> PriceSnapshot | None:
    """Get the most recent price snapshot for a card.

    Args:
        session: Active async database session.
        card_id: The internal card UUID.
        source: Price source name. Default "pokemontcg".
        condition: Card condition. Default "near_mint".

    Returns:
        The most recent PriceSnapshot, or None if no data exists.
    """
    result = await session.execute(
        select(PriceSnapshot)
        .where(PriceSnapshot.card_id == card_id)
        .where(PriceSnapshot.source == source)
        .where(PriceSnapshot.condition == condition)
        .order_by(PriceSnapshot.scraped_at.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def aggregate_daily_prices(
    session: AsyncSession,
    target_date: date,
    source: str = "pokemontcg",
) -> int:
    """Roll up price_snapshots into price_daily for a given date.

    Computes min/max/avg/count aggregates per card per source per day.
    Uses PostgreSQL's INSERT ... ON CONFLICT UPDATE to be idempotent.
    open/close are set to avg (sufficient for MVP; exact OHLCV requires
    separate first/last queries that add complexity without much value yet).

    Args:
        session: Active async database session.
        target_date: The date to aggregate.
        source: The price source to aggregate.

    Returns:
        Number of cards aggregated.
    """
    from sqlalchemy import cast, Date as DateType
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    # Simple GROUP BY — no window functions (window functions can't be
    # combined with GROUP BY in the same query level in SQL)
    stmt = (
        select(
            PriceSnapshot.card_id,
            PriceSnapshot.source,
            PriceSnapshot.condition,
            func.max(PriceSnapshot.price_market).label("price_high"),
            func.min(PriceSnapshot.price_market).label("price_low"),
            func.avg(PriceSnapshot.price_market).label("price_avg"),
            func.count(PriceSnapshot.id).label("volume"),
        )
        .where(cast(PriceSnapshot.scraped_at, DateType) == target_date)
        .where(PriceSnapshot.source == source)
        .group_by(
            PriceSnapshot.card_id,
            PriceSnapshot.source,
            PriceSnapshot.condition,
        )
    )

    rows = (await session.execute(stmt)).fetchall()

    for row in rows:
        # Use pg_insert with ON CONFLICT DO UPDATE — session.merge() won't work here
        # because the unique constraint is on (card_id, source, condition, date),
        # not the UUID primary key that merge uses.
        insert_stmt = pg_insert(PriceDaily).values(
            card_id=row.card_id,
            source=row.source,
            condition=row.condition,
            date=target_date,
            price_open=row.price_avg,   # MVP: use avg as open/close proxy
            price_close=row.price_avg,
            price_high=row.price_high,
            price_low=row.price_low,
            price_avg=row.price_avg,
            volume=row.volume,
        )
        upsert_stmt = insert_stmt.on_conflict_do_update(
            constraint="uq_price_daily",
            set_={
                "price_high": insert_stmt.excluded.price_high,
                "price_low": insert_stmt.excluded.price_low,
                "price_avg": insert_stmt.excluded.price_avg,
                "volume": insert_stmt.excluded.volume,
            },
        )
        await session.execute(upsert_stmt)

    logger.info("aggregated daily prices", date=str(target_date), source=source, count=len(rows))
    return len(rows)
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -m pytest ../tests/test_services/test_price_service.py -v
```

Expected: All 4 tests pass.

- [ ] **Step 6: Commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/src/services/ tests/test_services/
git commit -m "feat: add price_service — save snapshots, compute 24h change, aggregate to daily"
```

---

## Task 10: Card Sync Service + Seed Script

> **What & Why:** The seed script (`seed_cards.py`) does the initial one-time population of the card catalog. The card sync job does incremental daily updates. Both use the same `upsert_card` function, which uses PostgreSQL's `ON CONFLICT DO UPDATE` to handle duplicates safely — running the seed script twice won't create duplicate rows.

**Files:**
- Create: `backend/src/services/card_service.py`
- Create: `backend/scripts/__init__.py`
- Create: `backend/scripts/seed_cards.py`

- [ ] **Step 1: Create `backend/src/services/card_service.py`**

```python
from __future__ import annotations

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.card import Card, CardSet
from src.scrapers.pokemon_tcg import CardData

logger = structlog.get_logger(__name__)


async def upsert_card_set(session: AsyncSession, set_code: str, name: str, series: str | None = None, release_date: str | None = None, total_cards: int | None = None) -> str:
    """Insert or update a card set. Returns the set's internal UUID.

    Uses ON CONFLICT DO UPDATE on set_code so it's idempotent.
    """
    # Check if set already exists
    result = await session.execute(
        select(CardSet).where(CardSet.set_code == set_code)
    )
    existing = result.scalar_one_or_none()

    if existing:
        existing.name = name
        if series:
            existing.series = series
        if release_date:
            existing.release_date = release_date
        if total_cards:
            existing.total_cards = total_cards
        return existing.id

    card_set = CardSet(
        name=name,
        series=series,
        release_date=release_date,
        total_cards=total_cards,
        set_code=set_code,
    )
    session.add(card_set)
    await session.flush()  # flush to get the generated id
    logger.debug("created card set", set_code=set_code, name=name)
    return card_set.id


async def upsert_card(session: AsyncSession, card_data: CardData, set_id: str | None = None) -> Card:
    """Insert or update a card. Returns the Card instance.

    Uses pokemon_tcg_id as the unique identifier for upserts.
    If a card with the same pokemon_tcg_id exists, its metadata is updated.
    """
    result = await session.execute(
        select(Card).where(Card.pokemon_tcg_id == card_data.pokemon_tcg_id)
    )
    existing = result.scalar_one_or_none()

    if existing:
        existing.name = card_data.name
        existing.card_number = card_data.card_number
        existing.rarity = card_data.rarity
        existing.card_type = card_data.card_type
        existing.hp = card_data.hp
        existing.image_url = card_data.image_url
        if set_id:
            existing.set_id = set_id
        return existing

    card = Card(
        name=card_data.name,
        set_id=set_id,
        card_number=card_data.card_number,
        rarity=card_data.rarity,
        card_type=card_data.card_type,
        hp=card_data.hp,
        image_url=card_data.image_url,
        pokemon_tcg_id=card_data.pokemon_tcg_id,
    )
    session.add(card)
    await session.flush()
    return card


async def sync_cards_from_api(
    session: AsyncSession,
    cards: list[CardData],
) -> tuple[int, int]:
    """Upsert a batch of cards (and their sets) from API data.

    Args:
        session: Active async database session.
        cards: List of CardData from the scraper.

    Returns:
        Tuple of (cards_upserted, prices_stored).
    """
    from src.services.price_service import save_price_snapshot

    set_id_cache: dict[str, str] = {}
    cards_count = 0
    prices_count = 0

    for card_data in cards:
        # Upsert the set first (if we have set data)
        set_id: str | None = None
        if card_data.set_data and card_data.set_data.set_code:
            code = card_data.set_data.set_code
            if code not in set_id_cache:
                set_id_cache[code] = await upsert_card_set(
                    session,
                    set_code=code,
                    name=card_data.set_data.name,
                    series=card_data.set_data.series,
                    release_date=card_data.set_data.release_date,
                    total_cards=card_data.set_data.total_cards,
                )
            set_id = set_id_cache[code]

        # Upsert the card
        card = await upsert_card(session, card_data, set_id=set_id)
        cards_count += 1

        # Save price snapshot if available
        if card_data.price and card_data.price.price_market is not None:
            await save_price_snapshot(session, card.id, card_data.price)
            prices_count += 1

    return cards_count, prices_count
```

- [ ] **Step 2: Create `backend/scripts/__init__.py`** (empty)

- [ ] **Step 3: Create `backend/scripts/seed_cards.py`**

> **Key concept:** The seed script uses `asyncio.run()` to run async code from a regular Python script. It batches commits every 500 cards to avoid holding a single huge transaction open. Progress logging shows "Synced X / Y cards..." so you know it's working.

```python
from __future__ import annotations

"""One-time script to populate the card catalog from the Pokemon TCG API.

Usage:
    cd backend
    python scripts/seed_cards.py

    # Seed only the first page (for testing):
    python scripts/seed_cards.py --pages 1
"""

import asyncio
import sys
from pathlib import Path

# Add backend/src to path
sys.path.insert(0, str(Path(__file__).parent.parent))

import argparse
import structlog

from src.config import get_settings
from src.database import AsyncSessionLocal
from src.scrapers.pokemon_tcg import PokemonTCGScraper
from src.services.card_service import sync_cards_from_api

logger = structlog.get_logger("seed_cards")

BATCH_SIZE = 500  # commit every N cards


async def seed(max_pages: int | None = None) -> None:
    """Run the full card catalog sync."""
    settings = get_settings()
    scraper = PokemonTCGScraper(api_key=settings.pokemon_tcg_api_key)

    total_cards = 0
    total_prices = 0
    page = 1

    async with scraper:
        while True:
            cards, total_count = await scraper.fetch_cards_page(page=page)
            if not cards:
                break

            async with AsyncSessionLocal() as session:
                n_cards, n_prices = await sync_cards_from_api(session, cards)
                await session.commit()

            total_cards += n_cards
            total_prices += n_prices

            logger.info(
                "progress",
                synced=total_cards,
                total=total_count,
                prices=total_prices,
                page=page,
            )
            print(f"Synced {total_cards} / {total_count} cards ({total_prices} prices)...")

            if total_cards >= total_count:
                break
            if max_pages and page >= max_pages:
                logger.info("stopping at max_pages limit", max_pages=max_pages)
                break
            page += 1

    print(f"\nDone! Synced {total_cards} cards with {total_prices} price snapshots.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Pokemon TCG card catalog")
    parser.add_argument("--pages", type=int, default=None, help="Max pages to fetch (for testing)")
    args = parser.parse_args()
    asyncio.run(seed(max_pages=args.pages))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: Test seed with 1 page (against local DB)**

Make sure Docker is running and migrations are applied:

```bash
cd /Users/timato/Documents/pokepulse
make docker-up
make migrate
```

Then run the seed with just 1 page (~250 cards):

```bash
cd /Users/timato/Documents/pokepulse/backend
python scripts/seed_cards.py --pages 1
```

Expected output:
```
Synced 250 / 18234 cards (183 prices)...

Done! Synced 250 cards with 183 price snapshots.
```

Verify in DB:
```bash
docker exec -it pokepulse-db-1 psql -U postgres -d pokepulse -c "SELECT COUNT(*) FROM cards; SELECT COUNT(*) FROM price_snapshots;"
```

Expected: `count = 250` and `count > 0` for price_snapshots.

- [ ] **Step 5: Commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/src/services/card_service.py backend/scripts/
git commit -m "feat: add card_service with upsert logic and seed_cards.py script"
```

---

## Task 11: Scheduler + Jobs

> **What & Why:** APScheduler's `AsyncIOScheduler` runs jobs on the same event loop as the Discord bot and FastAPI server. This is what makes the "single Railway process" architecture work — all three components share one async event loop without blocking each other. The scheduler is configured here; the actual job logic is in separate `jobs/` files to keep the scheduler small and focused.

**Files:**
- Create: `backend/src/jobs/__init__.py`
- Create: `backend/src/jobs/scheduler.py`
- Create: `backend/src/jobs/scrape_prices.py`
- Create: `backend/src/jobs/sync_cards.py`
- Create: `backend/src/jobs/aggregate_prices.py`

- [ ] **Step 1: Create `backend/src/jobs/__init__.py`** (empty)

- [ ] **Step 2: Create `backend/src/jobs/scrape_prices.py`**

```python
from __future__ import annotations

import structlog

from src.database import AsyncSessionLocal
from src.scrapers.pokemon_tcg import PokemonTCGScraper
from src.services.card_service import sync_cards_from_api
from src.config import get_settings

logger = structlog.get_logger(__name__)


async def scrape_prices_job() -> None:
    """Fetch latest prices for all tracked cards.

    Called by the scheduler every 30 minutes.
    Fetches all cards from pokemontcg.io and saves new price snapshots.
    """
    settings = get_settings()
    logger.info("starting price scrape job")

    async with PokemonTCGScraper(api_key=settings.pokemon_tcg_api_key) as scraper:
        # For regular runs, fetch all cards (API handles pagination)
        # In future, optimize to only fetch top N by market cap
        all_cards = await scraper.fetch_all_cards()

        async with AsyncSessionLocal() as session:
            cards_count, prices_count = await sync_cards_from_api(session, all_cards)
            await session.commit()

    logger.info(
        "price scrape job complete",
        cards_updated=cards_count,
        prices_stored=prices_count,
    )
```

- [ ] **Step 3: Create `backend/src/jobs/sync_cards.py`**

```python
from __future__ import annotations

import structlog

from src.database import AsyncSessionLocal
from src.scrapers.pokemon_tcg import PokemonTCGScraper
from src.services.card_service import sync_cards_from_api
from src.config import get_settings

logger = structlog.get_logger(__name__)


async def sync_cards_job() -> None:
    """Sync card catalog from pokemontcg.io API.

    Called by the scheduler daily at 3AM UTC.
    Updates card metadata for any newly released cards.
    """
    settings = get_settings()
    logger.info("starting card sync job")

    async with PokemonTCGScraper(api_key=settings.pokemon_tcg_api_key) as scraper:
        all_cards = await scraper.fetch_all_cards()
        async with AsyncSessionLocal() as session:
            cards_count, _ = await sync_cards_from_api(session, all_cards)
            await session.commit()

    logger.info("card sync job complete", cards_synced=cards_count)
```

- [ ] **Step 4: Create `backend/src/jobs/aggregate_prices.py`**

```python
from __future__ import annotations

from datetime import date, timedelta

import structlog

from src.database import AsyncSessionLocal
from src.services.price_service import aggregate_daily_prices

logger = structlog.get_logger(__name__)


async def aggregate_prices_job() -> None:
    """Roll up yesterday's price snapshots into price_daily.

    Called by the scheduler daily at midnight UTC.
    Aggregates all snapshots from the previous day into OHLCV rows.
    """
    yesterday = date.today() - timedelta(days=1)
    logger.info("starting daily price aggregation", date=str(yesterday))

    async with AsyncSessionLocal() as session:
        count = await aggregate_daily_prices(session, target_date=yesterday)
        await session.commit()

    logger.info("daily price aggregation complete", date=str(yesterday), cards_aggregated=count)
```

- [ ] **Step 5: Create `backend/src/jobs/scheduler.py`**

> **Key concept:** `AsyncIOScheduler` runs jobs as coroutines on the existing event loop. `misfire_grace_time=60` means if a job is more than 60 seconds late (e.g., the process was briefly down), it still runs rather than being skipped. `coalesce=True` means if multiple missed runs accumulate, only one runs.

```python
from __future__ import annotations

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from src.config import get_settings
from src.jobs.scrape_prices import scrape_prices_job
from src.jobs.sync_cards import sync_cards_job
from src.jobs.aggregate_prices import aggregate_prices_job

logger = structlog.get_logger(__name__)


def create_scheduler() -> AsyncIOScheduler:
    """Build and configure the APScheduler instance.

    Jobs:
    - Price scrape: every 30 minutes
    - Card sync: daily at 3AM UTC
    - Price aggregation: daily at midnight UTC

    Returns:
        Configured (but not started) AsyncIOScheduler.
    """
    settings = get_settings()
    scheduler = AsyncIOScheduler(timezone="UTC")

    # Price scraping: every N minutes (configurable)
    scheduler.add_job(
        scrape_prices_job,
        trigger=IntervalTrigger(minutes=settings.price_scrape_interval_minutes),
        id="scrape_prices",
        name="Scrape price snapshots from pokemontcg.io",
        misfire_grace_time=60,
        coalesce=True,
        max_instances=1,  # prevent overlapping runs
    )

    # Daily card catalog sync at 3AM UTC
    scheduler.add_job(
        sync_cards_job,
        trigger=CronTrigger(hour=3, minute=0, timezone="UTC"),
        id="sync_cards",
        name="Sync card catalog from pokemontcg.io",
        misfire_grace_time=300,
        coalesce=True,
        max_instances=1,
    )

    # Daily price aggregation at midnight UTC
    scheduler.add_job(
        aggregate_prices_job,
        trigger=CronTrigger(hour=0, minute=5, timezone="UTC"),
        id="aggregate_prices",
        name="Aggregate price snapshots into daily OHLCV",
        misfire_grace_time=300,
        coalesce=True,
        max_instances=1,
    )

    logger.info(
        "scheduler configured",
        jobs=len(scheduler.get_jobs()),
        price_interval_minutes=settings.price_scrape_interval_minutes,
    )
    return scheduler
```

- [ ] **Step 6: Verify scheduler configuration loads without error**

```bash
cd /Users/timato/Documents/pokepulse/backend
python -c "from src.jobs.scheduler import create_scheduler; s = create_scheduler(); print('Jobs:', [j.name for j in s.get_jobs()])"
```

Expected:
```
Jobs: ['Scrape price snapshots from pokemontcg.io', 'Sync card catalog from pokemontcg.io', 'Aggregate price snapshots into daily OHLCV']
```

- [ ] **Step 7: Commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/src/jobs/
git commit -m "feat: add APScheduler with price scrape, card sync, and daily aggregation jobs"
```

---

## Task 12: FastAPI App (minimal) + Entry Point

> **What & Why:** We set up FastAPI now even though Phase 2 adds the real routes. The minimal app serves as the `asyncio.gather()` partner alongside the scheduler — it keeps the API surface available so Phase 2 bot code can call it directly if needed, and it starts the auto-generated OpenAPI docs page.

**Files:**
- Create: `backend/src/api/__init__.py`
- Create: `backend/src/api/main.py`
- Create: `backend/src/api/dependencies.py`
- Create: `backend/src/main.py`

- [ ] **Step 1: Create `backend/src/api/__init__.py`** (empty)

- [ ] **Step 2: Create `backend/src/api/dependencies.py`**

```python
from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_async_session


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency that provides a database session.

    Usage:
        @app.get("/items")
        async def read_items(db: AsyncSession = Depends(get_db)):
            ...
    """
    async for session in get_async_session():
        yield session
```

- [ ] **Step 3: Create `backend/src/api/main.py`**

```python
from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.config import get_settings

settings = get_settings()

app = FastAPI(
    title="PokePulse API",
    description="Pokemon TCG market intelligence platform",
    version="0.1.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "https://*.vercel.app"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health_check() -> dict[str, str]:
    """Health check endpoint for Railway deployment monitoring."""
    return {"status": "ok", "version": "0.1.0"}
```

- [ ] **Step 4: Create `backend/src/main.py`** (the entry point that wires everything together)

> **Key concept:** `asyncio.gather()` runs multiple async coroutines concurrently on the same event loop. This is how we run the bot, API server, and scheduler in a single process without any of them blocking the others. When Railway runs `python -m src.main`, all three start simultaneously.

```python
from __future__ import annotations

"""PokePulse main entry point.

Runs the scheduler + FastAPI server together.
The Discord bot is added in Phase 2.

Usage:
    cd backend
    python -m src.main
"""

import asyncio
import structlog
import uvicorn

from src.jobs.scheduler import create_scheduler

logger = structlog.get_logger(__name__)


async def run_api() -> None:
    """Run the FastAPI server."""
    config = uvicorn.Config(
        "src.api.main:app",
        host="0.0.0.0",
        port=8000,
        log_level="info",
    )
    server = uvicorn.Server(config)
    await server.serve()


async def run_scheduler() -> None:
    """Run the APScheduler."""
    scheduler = create_scheduler()
    scheduler.start()
    logger.info("scheduler started")
    # Keep running until cancelled
    try:
        while True:
            await asyncio.sleep(3600)
    except asyncio.CancelledError:
        scheduler.shutdown()
        logger.info("scheduler stopped")


async def main() -> None:
    """Start all services concurrently."""
    logger.info("starting PokePulse")
    await asyncio.gather(
        run_api(),
        run_scheduler(),
    )


if __name__ == "__main__":
    asyncio.run(main())
```

- [ ] **Step 5: Test the entry point starts**

```bash
cd /Users/timato/Documents/pokepulse/backend
timeout 5 python -m src.main 2>&1 | head -20 || true
```

Expected: Sees "starting PokePulse", "scheduler started", and Uvicorn starting on port 8000. Exits after 5 seconds (timeout).

- [ ] **Step 6: Test the health endpoint**

In one terminal, start the server:
```bash
cd /Users/timato/Documents/pokepulse/backend
python -m src.main &
sleep 2
curl http://localhost:8000/health
kill %1
```

Expected: `{"status":"ok","version":"0.1.0"}`

- [ ] **Step 7: Run full test suite**

```bash
cd /Users/timato/Documents/pokepulse
make test
```

Expected: All tests pass, coverage >50%.

- [ ] **Step 8: Final commit**

```bash
cd /Users/timato/Documents/pokepulse
git add backend/src/api/ backend/src/main.py
git commit -m "feat: add FastAPI app with health endpoint and main entry point wiring scheduler + API"
```

---

## Phase 1 Verification Checklist

Run these after all 12 tasks are complete:

- [ ] `make test` passes with >50% coverage
- [ ] `make lint` returns no errors
- [ ] `make typecheck` returns no errors
- [ ] `make docker-up && make migrate` succeeds, all 7 tables exist in DB
- [ ] `python backend/scripts/seed_cards.py --pages 1` populates 250 cards + price snapshots
- [ ] `curl http://localhost:8000/health` returns `{"status":"ok"}`
- [ ] `curl http://localhost:8000/docs` renders the OpenAPI documentation page
- [ ] Scheduler jobs are listed: `python -c "from src.jobs.scheduler import create_scheduler; print([j.name for j in create_scheduler().get_jobs()])"`

When all pass: **Phase 1 is complete. Begin Phase 2 plan.**

---

## What's Next

Phase 2 plan: `docs/superpowers/plans/2026-04-03-pokepulse-phase2.md`

Phase 2 will add:
- Discord bot with slash commands (/price, /track, /trending)
- Fuzzy card search via pg_trgm
- Alert evaluation job + DM dispatch
- Price embed builders

The Phase 2 plan will be written after Phase 1 verification passes.
