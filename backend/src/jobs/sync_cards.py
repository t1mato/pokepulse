from __future__ import annotations

import uuid

import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.database import get_db
from src.models.card import Card, CardSet
from src.scrapers.pokemon_tcg import CardData, PokemonTCGScraper, SetData

logger = structlog.get_logger(__name__)


async def run_card_sync() -> None:
    """Sync the complete card catalog from pokemontcg.io.

    Runs daily at 3 AM UTC. Uses upsert (INSERT ... ON CONFLICT DO UPDATE)
    so it's safe to re-run — existing cards are updated with any changes
    (new image URLs, corrected rarity, etc.) and new cards are added.

    This is an expensive operation (~72 API requests) so it only runs once
    per day. New set releases are picked up automatically the next morning.
    """
    log = logger.bind(job="card_sync")
    log.info("card_sync.started")

    sets_upserted = 0
    cards_upserted = 0

    try:
        async with PokemonTCGScraper() as scraper:
            sets, cards_with_prices = await scraper.fetch_all_cards()

            async with get_db() as db:
                # Upsert sets first (cards have FK to card_sets)
                sets_upserted = await _upsert_sets(db, sets)
                log.info("card_sync.sets_complete", sets_upserted=sets_upserted)

                # Upsert cards
                cards_upserted = await _upsert_cards(db, cards_with_prices)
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
    """Upsert card sets. Returns count of rows inserted/updated."""
    if not sets:
        return 0

    # Build a lookup of existing sets by pokemon_tcg_id
    existing_ids_result = await db.execute(select(CardSet.pokemon_tcg_id))
    existing_ids = {row[0] for row in existing_ids_result if row[0]}

    rows_to_upsert = []
    for s in sets:
        rows_to_upsert.append({
            "id": uuid.uuid4(),
            "name": s.name,
            "series": s.series,
            "release_date": s.release_date,
            "total_cards": s.total_cards,
            "set_code": s.set_code,
            "logo_url": s.logo_url,
            "pokemon_tcg_id": s.pokemon_tcg_id,
        })

    if not rows_to_upsert:
        return 0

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
    """Upsert cards. Returns count of rows inserted/updated.

    We look up the DB UUID for each card's set (via pokemon_tcg_id) before
    inserting, since cards reference sets by our internal UUID, not the API ID.
    """
    if not cards_with_prices:
        return 0

    # Build a map from pokemon_tcg_id → DB UUID for all sets
    set_id_result = await db.execute(select(CardSet.pokemon_tcg_id, CardSet.id))
    set_id_map: dict[str, uuid.UUID] = {row[0]: row[1] for row in set_id_result if row[0]}

    rows_to_upsert = []
    for card_data, _ in cards_with_prices:
        if not card_data.pokemon_tcg_id:
            continue

        set_uuid = set_id_map.get(card_data.set_pokemon_tcg_id or "")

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
            "pokemon_tcg_id": card_data.pokemon_tcg_id,
        })

    if not rows_to_upsert:
        return 0

    # Batch upsert in chunks to avoid parameter limit
    chunk_size = 500
    total = 0
    for i in range(0, len(rows_to_upsert), chunk_size):
        chunk = rows_to_upsert[i : i + chunk_size]
        stmt = pg_insert(Card).values(chunk)
        stmt = stmt.on_conflict_do_update(
            index_elements=["pokemon_tcg_id"],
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
