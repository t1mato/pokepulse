"""seed_cards.py — One-time script to populate the card catalog from PokeWallet.

Run with: make seed
         OR: cd backend && python -m scripts.seed_cards
         OR: cd backend && python -m scripts.seed_cards --full

What this does:
    1. Fetches all sets from the PokeWallet API
    2. Fetches cards for the top 20 most recent sets (default) or all sets (--full)
    3. Upserts card_sets and cards into the database, including pokewallet_id
    4. Logs progress as it goes

The scheduler then fetches prices every 3 hours for cards that have a pokewallet_id.

Rate limit context:
    PokeWallet free tier: 1,000 req/day.
    Default (20 sets): ~80 requests — completes in a single run.
    Full catalog (~200 sets): ~800+ requests — run across multiple days or upgrade tier.

Safe to re-run: uses INSERT ... ON CONFLICT DO UPDATE so existing rows are
updated rather than creating duplicates.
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


async def seed(full: bool = False) -> None:
    """Main seed function — runs the card catalog sync via PokeWallet."""
    from src.jobs.sync_cards import DEFAULT_MAX_SETS, run_card_sync

    max_sets = None if full else DEFAULT_MAX_SETS

    print("Clemont — Card Catalog Seed (via PokeWallet)")
    print("=" * 55)
    if full:
        print("Mode: FULL catalog (all sets — may take multiple runs on free tier)")
    else:
        print(f"Mode: Recent sets only (top {max_sets} sets — ~80 API requests)")
        print("Tip: pass --full to sync the entire catalog over multiple days.")
    print()

    try:
        await run_card_sync(max_sets=max_sets)
        print("\nCard catalog sync complete.")
        print("Next steps:")
        print("  1. Run `make dev` to start the bot + scheduler")
        print("  2. The scheduler will fetch prices every 3 hours")
        print("  3. Invite the bot to your Discord server and try /trending")
    except Exception as e:
        logger.error("seed.failed", error=str(e))
        print(f"\nSeed failed: {e}")
        print("\nCommon causes:")
        print("  - POKEWALLET_API_KEY not set in .env")
        print("  - DATABASE_URL not set in .env")
        print("  - PostgreSQL not running (try: docker-compose up -d)")
        print("  - Alembic migrations not applied (try: make migrate)")
        sys.exit(1)


if __name__ == "__main__":
    full_flag = "--full" in sys.argv
    asyncio.run(seed(full=full_flag))
