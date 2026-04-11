# CLAUDE.md — TCG Market Intelligence Bot

## Project Overview

You are building **Clemont**, a Pokemon TCG market intelligence platform consisting of a **Discord bot** and a **web dashboard** that tracks card prices across marketplaces in real-time, alerts users to price movements and deals, and predicts short-term price trends using time-series forecasting.

The target users are Pokemon TCG collectors and competitive players in Discord communities. The goal is to get real users — this is a portfolio project for a CS senior targeting ML/AI and full-stack roles, so technical depth matters. Every architectural choice should be defensible in an interview.

---

## Validated Design Decisions (Updated 2026-04-09)

These decisions were made during brainstorming and override any conflicting guidance below:

| Decision | Choice | Rationale |
|---|---|---|
| **Target scope** | Phases 1–3 only | Web dashboard (Phase 4–5) is a stretch goal |
| **Primary data source** | PokeWallet API | pokemontcg.io moved to paid; PokeWallet free tier provides TCGPlayer + CardMarket prices |
| **Secondary source** | eBay (optional, Phase 1+) | Adds real transaction prices for better ML signal |
| **Build order** | Data Pipeline First | Phase 1 must be complete before Phase 2 begins |
| **Launch commands** | /price, /track, /trending | These three must be polished before bot goes live |
| **Post-launch commands** | /portfolio, /forecast | Implement after launch commands are stable |

### scrapers/pokewallet.py is the PRIMARY price source

pokemontcg.io moved to a paid subscription model. `scrapers/pokewallet.py` replaces it.
PokeWallet free tier: 100 req/hr, 1,000 req/day. Returns TCGPlayer (USD) + CardMarket (EUR)
prices in each card response. Rate limit forces a priority-queue design: the top 100 cards
(by pokewallet_id presence) are refreshed every 3 hours rather than naive full-catalog polling.

`scrapers/pokemon_tcg.py` is kept in place but is no longer called by any job.
TCGPlayer scraping is NOT used (ToS risk, parser fragility).

### PokeWallet rate limit math
    Free tier: 1,000 req/day
    Scrape interval: every 3h (8 windows/day)
    Cards per window: 100 (config.price_scrape_card_limit)
    Daily total: 800 req/day — safely under cap with 200 req headroom for catalog syncs.

---

## Tech Stack

| Layer | Technology | Why |
|---|---|---|
| Language | Python 3.11+ | Primary language for all backend services |
| Discord Bot | `discord.py` (v2.x, slash commands) | Mature, async-native, good embed support |
| Web Framework | FastAPI | Async, auto-generates OpenAPI docs, Pydantic validation |
| Frontend | Next.js 14 (App Router) + TypeScript | Free Vercel hosting, React Server Components for fast loads |
| Charts | Recharts | Lightweight, composable, React-native |
| Database | PostgreSQL via Supabase | Free tier, built-in auth, REST API, realtime subscriptions |
| ORM | SQLAlchemy 2.0 (async) | Type-safe queries, migration support with Alembic |
| ML/Forecasting | Facebook Prophet + statsmodels (ARIMA) | Prophet handles seasonality well with small datasets; ARIMA as baseline |
| Task Scheduling | APScheduler | In-process cron for scrapers, no external infra needed |
| HTTP Client | `httpx` (async) | Connection pooling, rate limiting, retry support |
| HTML Parsing | `BeautifulSoup4` + `lxml` | For scraping pages without APIs |
| Caching | In-memory LRU (`cachetools`) initially, Redis later if needed | Zero cost to start |
| Deployment (bot) | Railway free tier | Always-on process for the bot |
| Deployment (web) | Vercel free tier | Auto-deploys from Git, edge network |
| CI/CD | GitHub Actions | Free for public repos |

---

## Project Structure

```
clemont/
├── CLAUDE.md                    # This file
├── README.md                    # Project documentation with screenshots
├── .env.example                 # Template for environment variables
├── .github/
│   └── workflows/
│       ├── test.yml             # Run tests on PR
│       └── lint.yml             # Ruff + mypy
│
├── backend/
│   ├── pyproject.toml           # Project deps (use uv or pip)
│   ├── alembic.ini
│   ├── alembic/
│   │   └── versions/            # DB migrations
│   │
│   ├── src/
│   │   ├── __init__.py
│   │   ├── config.py            # Pydantic Settings, loads .env
│   │   ├── database.py          # Async SQLAlchemy engine + session factory
│   │   │
│   │   ├── models/              # SQLAlchemy ORM models
│   │   │   ├── __init__.py
│   │   │   ├── card.py          # Card, CardSet, CardEdition
│   │   │   ├── price.py         # PriceSnapshot, PriceSource
│   │   │   ├── alert.py         # UserAlert, AlertTrigger
│   │   │   └── portfolio.py     # UserPortfolio, PortfolioEntry
│   │   │
│   │   ├── scrapers/            # Data ingestion
│   │   │   ├── __init__.py
│   │   │   ├── base.py          # Abstract BaseScraper with retry/rate-limit logic
│   │   │   ├── pokewallet.py    # PRIMARY: PokeWallet API (TCGPlayer + CardMarket prices)
│   │   │   └── pokemon_tcg.py   # ARCHIVED: pokemontcg.io client — kept but not called
│   │   │
│   │   ├── services/            # Business logic
│   │   │   ├── __init__.py
│   │   │   ├── price_service.py     # Price aggregation, cross-source comparison
│   │   │   ├── alert_service.py     # Alert evaluation and notification dispatch
│   │   │   ├── portfolio_service.py # Portfolio CRUD and valuation
│   │   │   ├── search_service.py    # Fuzzy card name matching
│   │   │   └── forecast_service.py  # ML forecasting (Prophet + ARIMA)
│   │   │
│   │   ├── bot/                 # Discord bot
│   │   │   ├── __init__.py
│   │   │   ├── main.py          # Bot entrypoint, loads cogs
│   │   │   ├── cogs/
│   │   │   │   ├── price.py     # /price command
│   │   │   │   ├── track.py     # /track, /untrack commands
│   │   │   │   ├── trending.py  # /trending command
│   │   │   │   ├── portfolio.py # /portfolio commands
│   │   │   │   └── forecast.py  # /forecast command
│   │   │   └── embeds/
│   │   │       ├── price_embed.py    # Rich embed formatters
│   │   │       └── chart_embed.py    # Matplotlib mini-charts as image attachments
│   │   │
│   │   ├── api/                 # FastAPI web API (serves the dashboard)
│   │   │   ├── __init__.py
│   │   │   ├── main.py          # FastAPI app, CORS, middleware
│   │   │   ├── dependencies.py  # DB session dependency injection
│   │   │   └── routes/
│   │   │       ├── cards.py     # GET /cards, /cards/{id}, /cards/search
│   │   │       ├── prices.py    # GET /prices/{card_id}/history
│   │   │       ├── alerts.py    # CRUD /alerts
│   │   │       ├── portfolio.py # CRUD /portfolio
│   │   │       ├── trending.py  # GET /trending
│   │   │       └── forecast.py  # GET /forecast/{card_id}
│   │   │
│   │   └── jobs/                # Scheduled tasks
│   │       ├── __init__.py
│   │       ├── scheduler.py     # APScheduler setup
│   │       ├── scrape_prices.py # Runs every 3 hours (PokeWallet rate limit)
│   │       ├── sync_cards.py    # Runs daily (new set releases)
│   │       ├── run_forecasts.py # Runs every 6 hours
│   │       └── evaluate_alerts.py # Runs after each price scrape
│   │
│   └── tests/
│       ├── conftest.py          # Fixtures: test DB, mock scrapers
│       ├── test_scrapers/
│       ├── test_services/
│       └── test_api/
│
├── frontend/
│   ├── package.json
│   ├── tsconfig.json
│   ├── tailwind.config.ts
│   ├── next.config.js
│   │
│   ├── src/
│   │   ├── app/
│   │   │   ├── layout.tsx       # Root layout with nav
│   │   │   ├── page.tsx         # Landing / trending dashboard
│   │   │   ├── cards/
│   │   │   │   ├── page.tsx     # Card search + browse
│   │   │   │   └── [id]/
│   │   │   │       └── page.tsx # Individual card detail + price chart
│   │   │   ├── portfolio/
│   │   │   │   └── page.tsx     # User portfolio tracker
│   │   │   └── deals/
│   │   │       └── page.tsx     # AI-detected deal feed
│   │   │
│   │   ├── components/
│   │   │   ├── ui/              # Reusable primitives (Button, Card, Input)
│   │   │   ├── PriceChart.tsx   # Recharts time-series chart
│   │   │   ├── CardSearch.tsx   # Search with autocomplete
│   │   │   ├── TrendingTable.tsx
│   │   │   ├── PortfolioSummary.tsx
│   │   │   └── DealCard.tsx
│   │   │
│   │   ├── lib/
│   │   │   ├── api.ts           # Typed fetch wrapper for FastAPI
│   │   │   └── utils.ts         # Formatting, date helpers
│   │   │
│   │   └── types/
│   │       └── index.ts         # Shared TypeScript interfaces
│   │
│   └── public/
│       └── og-image.png         # Social preview image
│
└── scripts/
    ├── seed_cards.py            # One-time: populate card catalog from Pokemon TCG API
    ├── backfill_prices.py       # One-time: scrape historical prices if available
    └── export_data.py           # Utility: export DB to CSV for analysis
```

---

## Database Schema

Design these tables in SQLAlchemy ORM models. Use UUID primary keys, created_at/updated_at timestamps on all tables, and proper indexes.

### Core Tables

```sql
-- Every unique Pokemon card (e.g., "Charizard ex" from Obsidian Flames)
cards
  id              UUID PRIMARY KEY
  name            VARCHAR(255) NOT NULL          -- "Charizard ex"
  set_id          UUID FK -> card_sets.id
  card_number     VARCHAR(20)                    -- "125/197"
  rarity          VARCHAR(50)                    -- "Double Rare", "Illustration Rare"
  card_type       VARCHAR(50)                    -- "Pokemon", "Trainer", "Energy"
  hp              INTEGER
  image_url       TEXT
  tcgplayer_id    VARCHAR(100) UNIQUE            -- For API cross-referencing
  pokemon_tcg_id  VARCHAR(100) UNIQUE            -- From pokemontcg.io (legacy, kept for reference)
  pokewallet_id   VARCHAR(100) UNIQUE            -- From PokeWallet API — used by price scrape job
  created_at      TIMESTAMPTZ DEFAULT NOW()
  updated_at      TIMESTAMPTZ DEFAULT NOW()

-- INDEX on (name), (set_id), (rarity), (tcgplayer_id)
-- Full-text search index on (name) using pg_trgm for fuzzy matching

card_sets
  id              UUID PRIMARY KEY
  name            VARCHAR(255) NOT NULL          -- "Obsidian Flames"
  series          VARCHAR(255)                   -- "Scarlet & Violet"
  release_date    DATE
  total_cards     INTEGER
  set_code        VARCHAR(20) UNIQUE             -- "sv3"
  logo_url        TEXT
  created_at      TIMESTAMPTZ DEFAULT NOW()

-- One row per card per source per scrape
price_snapshots
  id              UUID PRIMARY KEY
  card_id         UUID FK -> cards.id NOT NULL
  source          VARCHAR(50) NOT NULL           -- "tcgplayer", "pricecharting", "ebay"
  condition       VARCHAR(30) DEFAULT 'near_mint' -- "near_mint", "lightly_played", etc.
  price_market    DECIMAL(10,2)                  -- Market/average price
  price_low       DECIMAL(10,2)                  -- Lowest available
  price_mid       DECIMAL(10,2)                  -- Median
  price_high      DECIMAL(10,2)                  -- Highest recent sale
  currency        VARCHAR(3) DEFAULT 'USD'
  scraped_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()

-- INDEX on (card_id, source, scraped_at DESC) — the primary query pattern
-- INDEX on (scraped_at) for cleanup jobs
-- PARTITION by month on scraped_at if table grows large

-- Aggregated daily prices (materialized from snapshots for fast charting)
price_daily
  id              UUID PRIMARY KEY
  card_id         UUID FK -> cards.id NOT NULL
  source          VARCHAR(50) NOT NULL
  condition       VARCHAR(30) DEFAULT 'near_mint'
  date            DATE NOT NULL
  price_open      DECIMAL(10,2)                  -- First price of the day
  price_close     DECIMAL(10,2)                  -- Last price of the day
  price_high      DECIMAL(10,2)
  price_low       DECIMAL(10,2)
  price_avg       DECIMAL(10,2)
  volume          INTEGER                        -- Number of snapshots that day
  created_at      TIMESTAMPTZ DEFAULT NOW()

-- UNIQUE INDEX on (card_id, source, condition, date)

-- ML forecast outputs
price_forecasts
  id              UUID PRIMARY KEY
  card_id         UUID FK -> cards.id NOT NULL
  model_type      VARCHAR(30) NOT NULL           -- "prophet", "arima"
  forecast_date   DATE NOT NULL                  -- The date being predicted
  predicted_price DECIMAL(10,2) NOT NULL
  lower_bound     DECIMAL(10,2)                  -- Confidence interval
  upper_bound     DECIMAL(10,2)
  confidence      DECIMAL(5,4)                   -- 0.0 to 1.0
  generated_at    TIMESTAMPTZ DEFAULT NOW()

-- INDEX on (card_id, forecast_date DESC)

-- User alert subscriptions
user_alerts
  id              UUID PRIMARY KEY
  discord_user_id VARCHAR(50) NOT NULL           -- Discord user snowflake
  card_id         UUID FK -> cards.id NOT NULL
  alert_type      VARCHAR(30) NOT NULL           -- "price_drop", "price_spike", "below_threshold", "above_threshold", "anomaly"
  threshold       DECIMAL(10,2)                  -- Target price (nullable for anomaly type)
  is_active       BOOLEAN DEFAULT TRUE
  last_triggered  TIMESTAMPTZ
  created_at      TIMESTAMPTZ DEFAULT NOW()

-- INDEX on (discord_user_id), (card_id), (is_active)

-- User portfolio entries
portfolio_entries
  id              UUID PRIMARY KEY
  discord_user_id VARCHAR(50) NOT NULL
  card_id         UUID FK -> cards.id NOT NULL
  quantity        INTEGER DEFAULT 1
  purchase_price  DECIMAL(10,2)                  -- What they paid (optional)
  purchase_date   DATE
  condition       VARCHAR(30) DEFAULT 'near_mint'
  notes           TEXT
  created_at      TIMESTAMPTZ DEFAULT NOW()
  updated_at      TIMESTAMPTZ DEFAULT NOW()

-- INDEX on (discord_user_id)
```

---

## Phase 1 — Build First

Start here. Do not skip ahead. Each phase should be fully working and tested before moving on.

### 1A: Project scaffolding — COMPLETE
- Initialize the project structure shown above.
- Set up `pyproject.toml` with all backend dependencies.
- Set up the Next.js frontend with TypeScript and Tailwind.
- Create `.env.example` with all required environment variables:
  ```
  DATABASE_URL=postgresql+asyncpg://...
  SUPABASE_URL=https://xxx.supabase.co
  SUPABASE_ANON_KEY=...
  DISCORD_BOT_TOKEN=...
  DISCORD_APPLICATION_ID=...
  ```
- Set up Alembic for migrations with async support.
- Create a `Makefile` with common commands: `make dev`, `make test`, `make lint`, `make migrate`, `make seed`.

### 1B: Card catalog sync — COMPLETE
- `scrapers/pokewallet.py` — PokeWallet API client (replaces pokemontcg.io).
  - `fetch_all_sets()` → populates `card_sets` table.
  - `fetch_set_cards(set_code)` → populates `cards` table with `pokewallet_id`.
  - `scrape_card(pokewallet_id)` → fetches TCGPlayer + CardMarket prices for one card.
- `scripts/seed_cards.py` — run `make seed` to sync the 20 most recent sets (~80 API requests).
  - Pass `--full` flag to sync all sets (spread across multiple days on free tier).
- `jobs/sync_cards.py` — daily job, calls `PokeWalletScraper` to upsert sets and cards.

### 1C: Price scrapers — COMPLETE
- `scrapers/base.py` — `BaseScraper` with async HTTP, rate limiting, exponential backoff.
- `scrapers/pokewallet.py` — primary price source (see 1B). Returns TCGPlayer (USD) + CardMarket (EUR).
- `jobs/scrape_prices.py` — runs every 3 hours. Fetches top 100 cards by `pokewallet_id`, one request per card.
- Rate limit: 100 cards × 8 windows/day = 800 req/day (under PokeWallet's 1,000/day free cap).
- Daily aggregation job rolls up `price_snapshots` into `price_daily`.

### 1D: Scheduler — COMPLETE
- `jobs/scheduler.py` using APScheduler.
  - Price scraping: every 3 hours (PokeWallet rate limit — 8 windows/day × 100 cards).
  - Card sync: daily at 3 AM UTC.
  - Price aggregation: daily at midnight UTC.
- Runs in the same process as the Discord bot via `asyncio.gather()`.

---

## Phase 2 — Discord Bot

### Commands to implement (all as slash commands):

**`/price <card_name>`**
- Fuzzy search the card name using `pg_trgm` similarity matching.
- If multiple matches, show a select menu (Discord `StringSelect`) with top 5 results.
- Once a card is selected, show a rich embed with:
  - Card image (thumbnail)
  - Current market price from each source
  - 24h change (with green/red emoji indicators)
  - 7-day high/low range
  - Link to TCGPlayer listing
- Use Discord embed colors: green if price is up, red if down, gray if stable.

**`/track <card_name> [alert_type] [threshold]`**
- Let users subscribe to price alerts for a specific card.
- Alert types: `price_drop` (any drop > 5%), `price_spike` (any spike > 10%), `below` (drops below $X), `above` (rises above $X), `anomaly` (ML-detected unusual movement).
- Confirm subscription with an embed showing what they're tracking.
- Limit: 25 active alerts per user (prevent abuse).

**`/untrack <card_name>`**
- Remove an alert subscription. Show active alerts and let them pick which to remove.

**`/trending`**
- Show the top 10 biggest price movers in the last 24 hours.
- Format as a numbered embed list with: card name, current price, % change, direction emoji.
- Add a "Full Dashboard →" button that links to the web app.

**`/portfolio add <card_name> [quantity] [purchase_price]`**
**`/portfolio view`**
**`/portfolio remove <card_name>`**
- Let users track their collection.
- `/portfolio view` shows: total cards, total estimated value, 24h portfolio change, top 5 most valuable cards.

**`/forecast <card_name>`**
- Show the ML price forecast for the next 7 days.
- Generate a matplotlib chart (rendered to PNG, sent as file attachment) showing:
  - Historical prices (last 30 days) as a solid line.
  - Forecast as a dashed line with shaded confidence interval.
  - Mark today with a vertical line.
- Include a text summary: "Predicted to [rise/fall] [X%] over the next 7 days. Confidence: [high/medium/low]."

### Alert delivery
- When the alert evaluation job detects a trigger, DM the user via Discord with a rich embed showing what triggered, current price, and a chart.
- Batch alerts: if multiple cards trigger at once, send one message with multiple embeds (max 10 per message).
- Rate limit DMs to prevent Discord API abuse: max 1 DM per user per 5 minutes, queue the rest.

### Bot UX details
- Add a `/help` command that explains all commands.
- All commands should have autocomplete for card names (use Discord's autocomplete interaction).
- Add error handling: friendly messages for "card not found", "too many alerts", "API error", etc.
- Add a cooldown of 5 seconds per user per command to prevent spam.

---

## Phase 3 — ML Forecasting

### Time-series forecasting with Prophet
- For each card with 30+ days of price history, train a Prophet model.
- Feature engineering:
  - Day of week (weekday vs weekend affects TCG sales).
  - Set release dates as changepoints (new set releases cause price shifts in older cards).
  - Tournament result dates as regressors if available.
  - Month-level seasonality (holiday season = higher prices).
- Store predictions in `price_forecasts` table with confidence intervals.
- Retrain models every 6 hours with latest data.

### ARIMA baseline
- Also run a simple ARIMA(1,1,1) model as a baseline comparison.
- Store both Prophet and ARIMA predictions — show the one with lower recent MAPE to users.
- In the forecast embed, include which model was used and its recent accuracy.

### Anomaly detection
- After each price scrape, compare the new price against the Prophet forecast.
- If the actual price falls outside the 95% confidence interval, flag it as an anomaly.
- Classify anomalies: "unexpected_spike", "unexpected_drop", "unusual_volume".
- Feed anomalies into the alert engine.

### Cold start handling
- Cards with < 30 days of history: use the set average trend as a prior.
- Cards with < 7 days: no forecast, show "Insufficient data — tracking" in the embed.
- New set releases: bootstrap with pre-order price data if available.

---

## Phase 4 — Web Dashboard

### Pages

**Landing page / Trending dashboard (`/`)**
- Hero section: "Pokemon TCG Market Intelligence" with a search bar.
- Trending cards grid: top movers (biggest % change in 24h), shown as cards with sparkline charts.
- Market summary: total cards tracked, average price movement, most active set.

**Card detail page (`/cards/[id]`)**
- Large price chart (Recharts `AreaChart`) with:
  - Toggle between 7d, 30d, 90d, all-time views.
  - Toggle between sources (TCGPlayer, PriceCharting, eBay).
  - Forecast overlay toggle (dashed line + shaded confidence interval).
- Current prices table from all sources.
- Price statistics: all-time high, all-time low, 30-day average, volatility score.
- Card metadata: image, set, rarity, HP, type.
- "Track this card" button (links to Discord bot invite if not authenticated).

**Card search page (`/cards`)**
- Search bar with debounced autocomplete (calls `/api/cards/search`).
- Filters: set, rarity, price range, type.
- Results as a responsive card grid with prices and mini sparklines.

**Portfolio page (`/portfolio`) — requires auth**
- Total portfolio value with 24h/7d/30d change.
- Breakdown chart (Recharts `PieChart`) by set or rarity.
- Table of all holdings with current value, gain/loss, % change.
- Add/remove cards (search + add form).

**Deals page (`/deals`)**
- Cards where the ML model predicts price increase but current price is relatively low.
- Sorted by confidence score.
- Each deal card shows: current price, predicted price in 7d, confidence, and reasoning.

### Frontend details
- Use Supabase Auth (Discord OAuth) so users can link their Discord account and sync portfolio/alerts between the bot and the web dashboard.
- Responsive design — mobile-first since many TCG collectors browse on phones.
- Dark mode by default (matches Discord aesthetic), with light mode toggle.
- Use `swr` or `react-query` for data fetching with stale-while-revalidate caching.

---

## Phase 5 — Polish

### Documentation
- Write a comprehensive README.md:
  - Project description and screenshots/GIF demos.
  - Architecture diagram (link to the Mermaid diagram or image).
  - Tech stack with rationale for each choice.
  - Setup instructions (local dev with Docker Compose, or manual).
  - API documentation link (auto-generated by FastAPI at `/docs`).
  - "Lessons learned" section covering technical tradeoffs.
- Add inline code comments for non-obvious decisions (e.g., why Prophet over LSTM, why this rate-limit strategy).

### Testing
- Unit tests for all services with mocked dependencies.
- Integration tests for API routes using `httpx.AsyncClient` + test database.
- Scraper tests using saved HTML fixtures (don't hit real sites in tests).
- At least 70% code coverage — test the business logic thoroughly.

### CI/CD
- GitHub Actions workflow:
  - On PR: lint (ruff + mypy), run tests, check coverage threshold.
  - On merge to main: deploy bot to Railway, deploy frontend to Vercel.

---

## Code Style & Conventions

- **Type hints everywhere.** Every function signature should have type annotations. Use `from __future__ import annotations` at the top of every file.
- **Pydantic models** for all API request/response schemas and configuration.
- **Async by default.** Use `async/await` for all I/O operations. The bot, API, and scrapers are all async.
- **Structured logging** with `structlog`. Include context (card_id, source, duration) in log entries.
- **Error handling**: Never let exceptions bubble up to the user. Catch, log, and return friendly error messages. Use custom exception classes (`CardNotFoundError`, `ScraperError`, `RateLimitExceeded`).
- **Linting**: `ruff` for formatting and linting, `mypy` for type checking (strict mode).
- **No hardcoded values.** All configuration (API URLs, rate limits, thresholds) goes in `config.py` loaded from environment variables with sensible defaults.
- **Docstrings** on all public functions and classes. Use Google-style docstrings.
- **Keep functions short.** If a function is over 30 lines, break it up.

---

## Environment & Deployment

### Local Development
- Use `uv` for Python dependency management (faster than pip).
- Provide a `docker-compose.yml` with a local PostgreSQL instance for development.
- Frontend: `npm run dev` (Next.js dev server with hot reload).
- Backend: `python -m src.bot.main` runs the bot + scheduler + API in one process.

### Production (free tier)
- **Bot + API + Scheduler**: Single Railway deployment running all three in one process via `asyncio.gather()`. Railway free tier supports always-on containers.
- **Frontend**: Vercel (auto-deploys from the `frontend/` directory on push to main).
- **Database**: Supabase free tier PostgreSQL (500MB storage, sufficient for months of price data).
- **Domain**: Optional. Railway provides a `*.up.railway.app` URL, Vercel provides `*.vercel.app`.

---

## Important Notes

- **Start with Phase 1 fully complete before moving to Phase 2.** Each phase builds on the previous one.
- **Respect rate limits.** Being blocked by TCGPlayer or other sources kills the project. Be conservative: 2-5 second delays between requests, respect robots.txt, use reasonable User-Agent strings. If in doubt, add more delay.
- **Scrape ethically.** Only scrape publicly available price data. Do not scrape content behind authentication or paywalls. Cache aggressively to reduce request volume.
- **Keep the free tier.** Every technology choice should work within free-tier limits. If something would require paid hosting, find an alternative.
- **Test scraper output.** Websites change their HTML structure. Write tests with saved fixtures and add monitoring for when parsers break.