"""seed_cards.py — One-time script to populate the card catalog from pokemontcg.io.

Run with: make seed
         OR: cd backend && python -m scripts.seed_cards

What this does:
    1. Fetches all ~18,000 Pokemon cards from the pokemontcg.io API
    2. Upserts card_sets and cards into the database
    3. Saves the initial TCGPlayer price snapshots for each card
    4. Logs progress as it goes

Expected duration: ~5 minutes (72 API requests at 2 req/sec = ~36 seconds
for the API calls; DB upsert is the bottleneck).

Safe to re-run: uses INSERT ... ON CONFLICT DO UPDATE so existing rows
are updated with any changes rather than creating duplicates.
"""

from __future__ import annotations

import asyncio
import sys

import structlog

structlog.configure(
    processors=[
        structlog.stdlib.add_log_level,
        structlog.dev.ConsoleRenderer(),
    ]
)

logger = structlog.get_logger(__name__)


async def seed() -> None:
    """Main seed function — runs the full card catalog sync."""
    print("🌱 PokePulse — Card Catalog Seed")
    print("=" * 50)
    print("Fetching all cards from pokemontcg.io API...")
    print("This will take ~5 minutes on the free API tier.\n")

    from src.jobs.sync_cards import run_card_sync

    try:
        await run_card_sync()
        print("\n✅ Card catalog sync complete!")
        print("Next steps:")
        print("  1. Run `make dev` to start the bot + scheduler")
        print("  2. The scheduler will fetch prices every 30 minutes")
        print("  3. Invite the bot to your Discord server and try /trending")
    except Exception as e:
        logger.error("seed.failed", error=str(e))
        print(f"\n❌ Seed failed: {e}")
        print("\nCommon causes:")
        print("  - DATABASE_URL not set in .env")
        print("  - PostgreSQL not running (try: docker-compose up -d)")
        print("  - Alembic migrations not applied (try: make migrate)")
        sys.exit(1)


if __name__ == "__main__":
    asyncio.run(seed())
