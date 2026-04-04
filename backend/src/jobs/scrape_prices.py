from __future__ import annotations

import structlog
from sqlalchemy import select

from src.database import get_db
from src.models.card import Card
from src.scrapers.pokemon_tcg import PokemonTCGScraper
from src.services.price_service import save_price_snapshot

logger = structlog.get_logger(__name__)

# Number of cards to scrape per run (top N by market activity).
# We scrape the full catalog every 6h, but target the top cards every 30min.
TOP_CARDS_LIMIT = 500


async def run_price_scrape() -> None:
    """Fetch the latest prices for all tracked cards.

    This job runs every 30 minutes. It:
      1. Loads the top N cards by card_id (future: sort by market cap/volume)
      2. Fetches a page of cards from pokemontcg.io API (includes prices)
      3. Saves each price variant as a PriceSnapshot

    Why paginate the API instead of fetching card-by-card?
    The pokemontcg.io API returns prices in bulk — we get 250 cards'
    prices per request. Fetching one card at a time would use 250x more
    of our daily rate limit.

    The full catalog (~72 pages × 250 cards) runs every 6 hours.
    The top-500 cards run every 30 minutes for fresher data on popular cards.
    """
    log = logger.bind(job="price_scrape")
    log.info("price_scrape.started")

    snapshot_count = 0
    error_count = 0

    try:
        async with PokemonTCGScraper() as scraper:
            async with get_db() as db:
                # Load cards that need price updates
                # Future: prioritize by last_scraped_at, market cap, etc.
                stmt = select(Card).where(Card.pokemon_tcg_id.is_not(None)).limit(TOP_CARDS_LIMIT)
                result = await db.execute(stmt)
                cards = result.scalars().all()

                if not cards:
                    log.info("price_scrape.no_cards", reason="database empty — run make seed first")
                    return

                log.info("price_scrape.cards_loaded", count=len(cards))

                # Fetch prices in pages of 250 (API max)
                # Group cards by page number based on their DB order
                page_size = 250
                for page_num in range(1, (len(cards) // page_size) + 2):
                    try:
                        page_data = await scraper.fetch_cards_page(
                            page=page_num,
                            page_size=page_size,
                        )
                        if not page_data:
                            break

                        for card_data, prices in page_data:
                            if not prices:
                                continue

                            # Find the matching card in our DB
                            matching_card = next(
                                (c for c in cards if c.pokemon_tcg_id == card_data.pokemon_tcg_id),
                                None,
                            )
                            if not matching_card:
                                continue

                            for price in prices:
                                try:
                                    await save_price_snapshot(
                                        db=db,
                                        card_id=matching_card.id,
                                        source="tcgplayer",
                                        condition=price.condition,
                                        price_market=price.price_market,
                                        price_low=price.price_low,
                                        price_mid=price.price_mid,
                                        price_high=price.price_high,
                                    )
                                    snapshot_count += 1
                                except Exception as e:
                                    error_count += 1
                                    log.warning(
                                        "price_scrape.snapshot_save_failed",
                                        card_id=str(matching_card.id),
                                        error=str(e),
                                    )

                    except Exception as e:
                        error_count += 1
                        log.error("price_scrape.page_failed", page=page_num, error=str(e))
                        continue

    except Exception as e:
        log.error("price_scrape.failed", error=str(e))
        raise

    log.info(
        "price_scrape.complete",
        snapshots_saved=snapshot_count,
        errors=error_count,
    )
