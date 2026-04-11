.PHONY: dev test lint migrate seed docker-up docker-down fmt check

# ── Local development ──────────────────────────────────────────────────────── #

# Start the Discord bot, FastAPI server, and APScheduler together.
# All three run in one asyncio event loop (asyncio.gather in bot/main.py).
dev:
	cd backend && python -m src.bot.main

# Start local PostgreSQL via Docker Compose.
docker-up:
	docker-compose up -d

# Stop local PostgreSQL. 
docker-down:
	docker-compose down

# ── Database ───────────────────────────────────────────────────────────────── #

# Apply all pending Alembic migrations.
migrate:
	cd backend && python -m alembic upgrade head

# Roll back the most recent migration (use with care).
migrate-down:
	cd backend && python -m alembic downgrade -1

# Show current migration status.
migrate-status:
	cd backend && python -m alembic current

# ── Seed & backfill ───────────────────────────────────────────────────────── #

# One-time: populate the card catalog from pokemontcg.io.
# Run this after `make migrate` to get data in the database.
seed:
	cd backend && python -m scripts.seed_cards

# ── Tests ──────────────────────────────────────────────────────────────────── #

# Run all tests with coverage report.
test:
	cd backend && python -m pytest --cov=src --cov-report=term-missing -v

# Run a specific test file or directory. Usage: make test-path PATH=tests/test_scrapers
test-path:
	cd backend && python -m pytest $(PATH) -v

# ── Linting & formatting ───────────────────────────────────────────────────── #

# Format code with ruff.
fmt:
	cd backend && python -m ruff format src tests scripts

# Run ruff linter (errors only).
lint:
	cd backend && python -m ruff check src tests scripts

# Run ruff + mypy (full static analysis). Used in CI.
check:
	cd backend && python -m ruff check src tests scripts && python -m mypy src

# Auto-fix ruff lint violations where possible.
fix:
	cd backend && python -m ruff check --fix src tests scripts
