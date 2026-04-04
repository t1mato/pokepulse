from __future__ import annotations

from dataclasses import dataclass

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.card import Card

logger = structlog.get_logger(__name__)


class CardNotFoundError(Exception):
    """Raised when a card search returns no results."""


@dataclass
class CardSearchResult:
    """A single card search result with its similarity score."""

    card: Card
    similarity: float  # 0.0 to 1.0; 1.0 = exact match


async def search_cards(
    db: AsyncSession,
    query: str,
    limit: int = 5,
    min_similarity: float = 0.1,
) -> list[CardSearchResult]:
    """Fuzzy-search cards by name using PostgreSQL pg_trgm similarity.

    Uses the GIN index created in the initial migration for O(log n) lookup.
    Results are ordered by similarity score descending — best match first.

    pg_trgm works by comparing "trigrams" (3-character substrings). For example:
        "pikachu" → {"pik", "ika", "kac", "ach", "chu"}
        "Pikachu" → same trigrams after lowercasing
    Two strings with many shared trigrams score high (close to 1.0).

    Args:
        db: Active database session.
        query: User-provided search string (can have typos).
        limit: Maximum number of results to return.
        min_similarity: Minimum similarity threshold (0.0–1.0).
                        Lower = more results but noisier. 0.1 is permissive.

    Returns:
        List of CardSearchResult sorted by similarity descending.

    Raises:
        CardNotFoundError: If no cards meet the minimum similarity threshold.
    """
    if not query.strip():
        raise CardNotFoundError("Search query cannot be empty.")

    # pg_trgm's similarity() function compares two strings.
    # We use ILIKE as a fallback component to catch exact substring matches
    # that might score low on trigram similarity (e.g. single-word queries).
    stmt = text("""
        SELECT
            id,
            name,
            set_id,
            card_number,
            rarity,
            card_type,
            hp,
            image_url,
            tcgplayer_id,
            pokemon_tcg_id,
            created_at,
            updated_at,
            similarity(name, :query) AS sim_score
        FROM cards
        WHERE
            similarity(name, :query) > :min_sim
            OR name ILIKE :ilike_query
        ORDER BY sim_score DESC, name ASC
        LIMIT :limit
    """)

    result = await db.execute(
        stmt,
        {
            "query": query,
            "min_sim": min_similarity,
            "ilike_query": f"%{query}%",
            "limit": limit,
        },
    )
    rows = result.mappings().all()

    if not rows:
        raise CardNotFoundError(f"No cards found matching '{query}'.")

    logger.debug(
        "search_service.results",
        query=query,
        count=len(rows),
        top_match=rows[0]["name"] if rows else None,
    )

    # Construct Card ORM objects from the raw row data.
    # We avoid a second ORM query since we already have all the columns.
    results: list[CardSearchResult] = []
    for row in rows:
        card = Card(
            id=row["id"],
            name=row["name"],
            set_id=row["set_id"],
            card_number=row["card_number"],
            rarity=row["rarity"],
            card_type=row["card_type"],
            hp=row["hp"],
            image_url=row["image_url"],
            tcgplayer_id=row["tcgplayer_id"],
            pokemon_tcg_id=row["pokemon_tcg_id"],
        )
        results.append(CardSearchResult(card=card, similarity=float(row["sim_score"])))

    return results


async def autocomplete_cards(
    db: AsyncSession,
    query: str,
    limit: int = 25,
) -> list[str]:
    """Fast autocomplete for Discord's interaction autocomplete handler.

    Discord requires autocomplete responses within 3 seconds, so this
    uses a simple ILIKE prefix match (indexed by the GIN trigram index)
    rather than the heavier similarity() function.

    Args:
        db: Active database session.
        query: Partial card name typed by the user.
        limit: Max suggestions (Discord allows up to 25).

    Returns:
        List of card name strings for the autocomplete dropdown.
    """
    if len(query) < 2:
        return []

    stmt = text("""
        SELECT DISTINCT name
        FROM cards
        WHERE name ILIKE :query
        ORDER BY name
        LIMIT :limit
    """)
    result = await db.execute(stmt, {"query": f"{query}%", "limit": limit})
    return [row[0] for row in result]
