from __future__ import annotations

import re
import uuid
from datetime import date

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_db
from src.models.card import Card, CardSet
from src.scrapers.pokewallet import CardData, PokeWalletScraper, SetData

logger = structlog.get_logger(__name__)

# How many of the most recent sets to sync by default.
# PokeWallet free tier: 1,000 req/day. Fetching ~20 sets × ~250 cards = ~80 req
# (if set endpoint returns cards in pages of 100). Stays well under the daily cap.
# Pass max_sets=None to sync all sets (spread over multiple days for large catalogs).
DEFAULT_MAX_SETS = 20

_MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


def _parse_release_date(raw: str | None) -> date | None:
    """Parse PokeWallet date strings like '3rd August, 2007' into date objects."""
    if not raw:
        return None
    # Strip ordinal suffixes: 1st, 2nd, 3rd, 4th, ...
    cleaned = re.sub(r"(\d+)(st|nd|rd|th)", r"\1", raw).replace(",", "").strip()
    parts = cleaned.split()
    if len(parts) == 3:
        try:
            day, month_str, year = int(parts[0]), parts[1].lower(), int(parts[2])
            month = _MONTHS.get(month_str)
            if month:
                return date(year, month, day)
        except (ValueError, TypeError):
            pass
    return None


async def run_card_sync(max_sets: int | None = DEFAULT_MAX_SETS) -> None:
    """Sync the card catalog from PokeWallet.

    Runs daily at 3 AM UTC. Uses upsert (INSERT ... ON CONFLICT DO UPDATE) so
    it's safe to re-run — existing rows are updated and new cards are added.

    Strategy:
        1. Fetch all sets from PokeWallet → upsert into card_sets.
        2. For each set (most recent first, up to max_sets): fetch cards →
           upsert into cards with pokewallet_id populated.

    The pokewallet_id column is what links cards to the price scrape job —
    only cards with a pokewallet_id will have prices fetched on each run.

    Args:
        max_sets: Limit sync to this many sets (sorted newest-first). Pass
                  None to sync all sets (expensive — spread over multiple days).
    """
    log = logger.bind(job="card_sync", max_sets=max_sets)
    log.info("card_sync.started")

    sets_upserted = 0
    cards_upserted = 0

    try:
        async with PokeWalletScraper() as scraper:
            # Step 1: fetch and upsert all sets
            all_sets = await scraper.fetch_all_sets()

            # Sort newest-first (by set code — lexicographic works for sv/swsh/etc.)
            # and limit to max_sets if specified
            sets_to_sync = all_sets
            if max_sets is not None:
                # Reverse-sort so newest sets are first; take the top N
                sets_to_sync = sorted(all_sets, key=lambda s: s.set_code or "", reverse=True)[:max_sets]

            async with get_db() as db:
                sets_upserted = await _upsert_sets(db, all_sets)
                log.info("card_sync.sets_complete", total_sets=len(all_sets), sets_upserted=sets_upserted)

            log.info("card_sync.syncing_sets", count=len(sets_to_sync))

            # Step 2: fetch cards for each selected set
            all_cards_with_prices: list[tuple[CardData, list]] = []
            for set_data in sets_to_sync:
                if not set_data.set_code:
                    continue
                log.info("card_sync.fetching_set", set_code=set_data.set_code, set_name=set_data.name)
                cards = await scraper.fetch_set_cards(set_data.set_code)
                all_cards_with_prices.extend(cards)
                log.info("card_sync.set_fetched", set_code=set_data.set_code, cards=len(cards))

            async with get_db() as db:
                cards_upserted = await _upsert_cards(db, all_cards_with_prices)
                log.info("card_sync.cards_complete", cards_upserted=cards_upserted)

    except Exception as e:
        log.error("card_sync.failed", error=str(e))
        raise

    log.info(
        "card_sync.complete",
        sets_upserted=sets_upserted,
        cards_upserted=cards_upserted,
    )


async def _upsert_sets(db: AsyncSession, sets: list[SetData]) -> int:
    """Upsert card sets. Returns count of rows inserted/updated.

    We store PokeWallet's set_code as pokemon_tcg_id in the DB because:
      1. PokeWallet uses the same set codes as pokemontcg.io (sv3, swsh9, etc.)
      2. Existing card rows reference card_sets via pokemon_tcg_id
      3. This avoids a breaking migration on card_sets
    """
    if not sets:
        return 0

    # Deduplicate by pokemon_tcg_id — keep last occurrence to avoid
    # "ON CONFLICT DO UPDATE command cannot affect row a second time" error
    seen: dict[str, dict] = {}
    for s in sets:
        key = s.set_code or s.pokewallet_set_id or ""
        seen[key] = {
            "id": uuid.uuid4(),
            "name": s.name,
            "series": s.series,
            "release_date": _parse_release_date(s.release_date),
            "total_cards": s.total_cards,
            "set_code": s.set_code,
            "logo_url": s.logo_url,
            # Use the numeric pokewallet_set_id as pokemon_tcg_id — cards reference sets
            # by this numeric ID (card_info.set_code in the cards endpoint), so we must
            # store it here to allow _upsert_cards to find the DB UUID by numeric ID.
            # human-readable set_code (e.g. "sv3") is stored separately in set_code column.
            "pokemon_tcg_id": s.pokewallet_set_id or s.set_code,
        }

    rows_to_upsert = list(seen.values())
    stmt = pg_insert(CardSet).values(rows_to_upsert)
    stmt = stmt.on_conflict_do_update(
        index_elements=["pokemon_tcg_id"],
        set_={
            "name": stmt.excluded.name,
            "series": stmt.excluded.series,
            "release_date": stmt.excluded.release_date,
            "total_cards": stmt.excluded.total_cards,
            "set_code": stmt.excluded.set_code,
            "logo_url": stmt.excluded.logo_url,
        },
    )
    await db.execute(stmt)
    return len(rows_to_upsert)


async def _upsert_cards(
    db: AsyncSession,
    cards_with_prices: list[tuple[CardData, list]],
) -> int:
    """Upsert cards with their pokewallet_id. Returns count inserted/updated.

    Looks up the DB UUID for each card's set via pokemon_tcg_id (which is set_code).
    The CardData.pokewallet_set_id field should match the set's set_code / pokemon_tcg_id,
    since both PokeWallet and our DB use the same set code format (sv3, swsh9, etc.).
    """
    if not cards_with_prices:
        return 0

    # Build map: pokemon_tcg_id (= set_code) → DB UUID
    set_id_result = await db.execute(select(CardSet.pokemon_tcg_id, CardSet.id))
    set_id_map: dict[str, uuid.UUID] = {row[0]: row[1] for row in set_id_result if row[0]}

    rows_to_upsert = []
    for card_data, _ in cards_with_prices:
        if not card_data.pokewallet_id:
            continue

        # pokewallet_set_id is the set's ID from PokeWallet — matches our set_code / pokemon_tcg_id
        set_uuid = set_id_map.get(card_data.pokewallet_set_id or "")

        rows_to_upsert.append({
            "id": uuid.uuid4(),
            "name": card_data.name,
            "set_id": set_uuid,
            "card_number": card_data.card_number,
            "rarity": card_data.rarity,
            "card_type": card_data.card_type,
            "hp": card_data.hp,
            "image_url": card_data.image_url,
            "tcgplayer_id": card_data.tcgplayer_id,
            # pokewallet_id is new — this is what links cards to the price scrape job
            "pokewallet_id": card_data.pokewallet_id,
        })

    if not rows_to_upsert:
        return 0

    # Batch upsert in chunks to avoid PostgreSQL parameter limit
    chunk_size = 500
    total = 0
    for i in range(0, len(rows_to_upsert), chunk_size):
        chunk = rows_to_upsert[i : i + chunk_size]
        stmt = pg_insert(Card).values(chunk)
        stmt = stmt.on_conflict_do_update(
            # Conflict on pokewallet_id: update metadata if card already exists
            index_elements=["pokewallet_id"],
            set_={
                "name": stmt.excluded.name,
                "set_id": stmt.excluded.set_id,
                "card_number": stmt.excluded.card_number,
                "rarity": stmt.excluded.rarity,
                "card_type": stmt.excluded.card_type,
                "hp": stmt.excluded.hp,
                "image_url": stmt.excluded.image_url,
                "tcgplayer_id": stmt.excluded.tcgplayer_id,
            },
        )
        await db.execute(stmt)
        total += len(chunk)

    return total
