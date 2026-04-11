from __future__ import annotations

import structlog
from sqlalchemy import select

from src.config import get_settings
from src.database import get_db
from src.models.card import Card
from src.scrapers.pokewallet import PokeWalletScraper
from src.services.price_service import save_price_snapshot

logger = structlog.get_logger(__name__)


async def run_price_scrape() -> None:
    """Fetch the latest prices for top tracked cards via PokeWallet.

    Runs every 3 hours (price_scrape_interval_minutes = 180). Each run:
      1. Loads the top N cards that have a pokewallet_id (config.price_scrape_card_limit)
      2. Fetches GET /cards/:pokewallet_id for each card individually
      3. Saves each price variant as a PriceSnapshot

    Why individual fetches instead of bulk pages?
        PokeWallet's free tier allows 1,000 req/day. At 8 runs/day × 100 cards/run =
        800 requests/day — safely under the cap. The old pokemontcg.io scraper could
        fetch 250 prices in one request; PokeWallet is one card per request.

    Why filter on pokewallet_id IS NOT NULL?
        Cards without a pokewallet_id haven't been mapped yet. They'll gain a
        pokewallet_id when the next daily sync_cards run completes. Until then,
        we simply skip them rather than burning API calls on a name-search fallback.

    Future: prioritise cards by market cap / recent user activity.
    Currently: any card with a pokewallet_id is eligible, up to the limit.
    """
    settings = get_settings()
    log = logger.bind(job="price_scrape")
    log.info("price_scrape.started", card_limit=settings.price_scrape_card_limit)

    snapshot_count = 0
    error_count = 0

    try:
        async with PokeWalletScraper() as scraper, get_db() as db:
                # Only scrape cards that have been mapped to a PokeWallet ID.
                # Future enhancement: order by last_scraped_at ASC to rotate through the catalog.
                stmt = (
                    select(Card)
                    .where(Card.pokewallet_id.is_not(None))
                    .limit(settings.price_scrape_card_limit)
                )
                result = await db.execute(stmt)
                cards = result.scalars().all()

                if not cards:
                    log.info(
                        "price_scrape.no_cards",
                        reason="no cards with pokewallet_id — run 'make seed' first",
                    )
                    return

                log.info("price_scrape.cards_loaded", count=len(cards))

                for card in cards:
                    # scrape_card() takes the pokewallet_id in the pokemon_tcg_id parameter slot
                    # (inherited abstract method signature — see pokewallet.py for the explanation)
                    try:
                        price_dicts = await scraper.scrape_card(card.pokewallet_id)  # type: ignore[arg-type]
                    except Exception as e:
                        error_count += 1
                        log.error(
                            "price_scrape.card_failed",
                            card_id=str(card.id),
                            pokewallet_id=card.pokewallet_id,
                            error=str(e),
                        )
                        continue

                    for price in price_dicts:
                        try:
                            await save_price_snapshot(
                                db=db,
                                card_id=card.id,
                                source=price.get("source", "tcgplayer"),
                                condition=price.get("condition", "near_mint"),
                                price_market=price.get("price_market"),
                                price_low=price.get("price_low"),
                                price_mid=price.get("price_mid"),
                                price_high=price.get("price_high"),
                            )
                            snapshot_count += 1
                        except Exception as e:
                            error_count += 1
                            log.warning(
                                "price_scrape.snapshot_save_failed",
                                card_id=str(card.id),
                                error=str(e),
                            )

    except Exception as e:
        log.error("price_scrape.failed", error=str(e))
        raise

    log.info(
        "price_scrape.complete",
        snapshots_saved=snapshot_count,
        errors=error_count,
    )
