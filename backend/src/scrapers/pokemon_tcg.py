from __future__ import annotations

from decimal import Decimal
from typing import Any

import structlog
from pydantic import BaseModel, Field

from src.scrapers.base import BaseScraper, RateLimitExceeded, ScraperError

logger = structlog.get_logger(__name__)

POKEMON_TCG_API_BASE = "https://api.pokemontcg.io/v2"


class SetData(BaseModel):
    """Parsed card set from the pokemontcg.io API."""

    pokemon_tcg_id: str  # e.g. "sv3"
    name: str
    series: str | None = None
    release_date: str | None = None  # "YYYY/MM/DD" format
    total_cards: int | None = None
    set_code: str | None = None
    logo_url: str | None = None


class CardData(BaseModel):
    """Parsed card metadata from the pokemontcg.io API."""

    pokemon_tcg_id: str  # e.g. "sv3-125"
    name: str
    set_pokemon_tcg_id: str | None = None
    card_number: str | None = None
    rarity: str | None = None
    card_type: str | None = None  # "Pokemon", "Trainer", "Energy"
    hp: int | None = None
    image_url: str | None = None
    tcgplayer_id: str | None = None


class PriceData(BaseModel):
    """Price snapshot parsed from the tcgplayer section of the API response.

    The pokemontcg.io API includes TCGPlayer prices directly in each card's
    response under `tcgplayer.prices`. This is our primary price source.
    """

    source: str = "tcgplayer"
    condition: str
    price_market: Decimal | None = None
    price_low: Decimal | None = None
    price_mid: Decimal | None = None
    price_high: Decimal | None = None
    currency: str = "USD"


class PokemonTCGScraper(BaseScraper):
    """Client for the pokemontcg.io API.

    Handles both card catalog sync (sets + cards) and price extraction.
    The API returns TCGPlayer prices in the `tcgplayer.prices` field,
    making this our sole price source for Phase 1.

    Free tier: 1000 requests/day without an API key.
    With an API key: 20,000 requests/day.

    Rate limit strategy:
        Full catalog sync: ~72 pages × 250 cards = ~18k cards in ~72 requests.
        That's well within the 1000/day free limit for a one-time seed.
        Ongoing price scrapes: fetch by page filtered to top-N cards.
    """

    source_name = "pokemontcg"
    requests_per_second = 2.0  # Well under the 1000/day free limit

    def __init__(self) -> None:
        super().__init__()

    def _build_headers(self) -> dict[str, str]:
        """Return headers for the API, including optional API key."""
        headers: dict[str, str] = {}
        api_key = self._settings.pokemon_tcg_api_key
        if api_key:
            headers["X-Api-Key"] = api_key
        return headers

    async def scrape_card(self, pokemon_tcg_id: str) -> list[dict[str, Any]]:
        """Fetch current prices for a single card by its pokemontcg.io ID.

        Args:
            pokemon_tcg_id: Card ID like "sv3-125".

        Returns:
            List of price data dicts (one per condition variant), each
            suitable for inserting as a PriceSnapshot.

        Raises:
            ScraperError: If the API returns an error after retries.
        """
        url = f"{POKEMON_TCG_API_BASE}/cards/{pokemon_tcg_id}"
        log = logger.bind(scraper=self.source_name, card_id=pokemon_tcg_id)

        try:
            response = await self.get(url, headers=self._build_headers())
        except RateLimitExceeded:
            # Rate limit errors must propagate — the scheduler needs to back off
            raise
        except ScraperError:
            log.warning("pokemon_tcg.card_fetch_failed", card_id=pokemon_tcg_id)
            return []

        data = response.json().get("data", {})
        prices = self._extract_prices(data)
        log.debug("pokemon_tcg.card_prices_fetched", count=len(prices))
        return [p.model_dump() for p in prices]

    async def fetch_all_cards(
        self, page_size: int = 250
    ) -> tuple[list[SetData], list[tuple[CardData, list[PriceData]]]]:
        """Fetch the complete card catalog from pokemontcg.io.

        Paginates through all cards, yielding (CardData, [PriceData]) pairs.
        Logs progress every page so you can see the sync running.

        Args:
            page_size: Cards per page (max 250 per API spec).

        Returns:
            A tuple of (sets, cards_with_prices) where:
              - sets is a deduplicated list of SetData
              - cards_with_prices is a list of (CardData, [PriceData]) tuples
        """
        all_cards: list[tuple[CardData, list[PriceData]]] = []
        seen_sets: dict[str, SetData] = {}
        page = 1
        total_count: int | None = None

        log = logger.bind(scraper=self.source_name)

        while True:
            url = f"{POKEMON_TCG_API_BASE}/cards"
            params: dict[str, Any] = {"page": page, "pageSize": page_size}
            response = await self.get(url, headers=self._build_headers(), params=params)
            payload = response.json()

            if total_count is None:
                total_count = payload.get("totalCount", 0)

            card_rows = payload.get("data", [])
            if not card_rows:
                break

            for raw in card_rows:
                card_data = self._parse_card(raw)
                prices = self._extract_prices(raw)
                all_cards.append((card_data, prices))

                # Collect unique sets
                set_raw = raw.get("set", {})
                if set_raw:
                    set_id = set_raw.get("id", "")
                    if set_id and set_id not in seen_sets:
                        seen_sets[set_id] = self._parse_set(set_raw)
                        card_data.set_pokemon_tcg_id = set_id

            synced = len(all_cards)
            log.info(
                "pokemon_tcg.sync_progress",
                synced=synced,
                total=total_count,
                page=page,
            )
            print(f"  Synced {synced:,} / {total_count:,} cards (page {page})...")

            # Check if there are more pages
            if synced >= (total_count or 0):
                break
            page += 1

        log.info(
            "pokemon_tcg.sync_complete",
            total_cards=len(all_cards),
            total_sets=len(seen_sets),
        )
        return list(seen_sets.values()), all_cards

    async def fetch_cards_page(
        self,
        page: int = 1,
        page_size: int = 250,
        order_by: str = "name",
    ) -> list[tuple[CardData, list[PriceData]]]:
        """Fetch a single page of cards — used for incremental price updates.

        Args:
            page: Page number (1-indexed).
            page_size: Cards per page (max 250).
            order_by: Sort order (e.g. "name", "-set.releaseDate").

        Returns:
            List of (CardData, [PriceData]) tuples for this page.
        """
        url = f"{POKEMON_TCG_API_BASE}/cards"
        params: dict[str, Any] = {"page": page, "pageSize": page_size, "orderBy": order_by}
        response = await self.get(url, headers=self._build_headers(), params=params)
        data = response.json().get("data", [])
        return [(self._parse_card(raw), self._extract_prices(raw)) for raw in data]

    def _parse_set(self, raw: dict[str, Any]) -> SetData:
        """Extract SetData from the raw API set object."""
        images = raw.get("images", {})
        return SetData(
            pokemon_tcg_id=raw.get("id", ""),
            name=raw.get("name", ""),
            series=raw.get("series"),
            release_date=raw.get("releaseDate"),
            total_cards=raw.get("total"),
            set_code=raw.get("ptcgoCode") or raw.get("id"),
            logo_url=images.get("logo") or images.get("symbol"),
        )

    def _parse_card(self, raw: dict[str, Any]) -> CardData:
        """Extract CardData from the raw API card object."""
        images = raw.get("images", {})
        tcgplayer = raw.get("tcgplayer", {})
        set_raw = raw.get("set", {})

        # Extract TCGPlayer product ID from the URL
        tcgplayer_url: str = tcgplayer.get("url", "")
        tcgplayer_id: str | None = None
        if tcgplayer_url:
            # URL format: https://prices.tcgplayer.com/magic/.../{product_id}
            # or https://www.tcgplayer.com/product/{product_id}/...
            parts = [p for p in tcgplayer_url.rstrip("/").split("/") if p.isdigit()]
            if parts:
                tcgplayer_id = parts[-1]

        return CardData(
            pokemon_tcg_id=raw.get("id", ""),
            name=raw.get("name", ""),
            set_pokemon_tcg_id=set_raw.get("id"),
            card_number=raw.get("number"),
            rarity=raw.get("rarity"),
            card_type=raw.get("supertype"),  # "Pokémon", "Trainer", "Energy"
            hp=int(raw["hp"]) if raw.get("hp", "").isdigit() else None,
            image_url=images.get("small") or images.get("large"),
            tcgplayer_id=tcgplayer_id,
        )

    def _extract_prices(self, raw: dict[str, Any]) -> list[PriceData]:
        """Extract all price variants from the tcgplayer.prices field.

        The API returns prices for multiple conditions (normal, holofoil,
        reverseHolofoil, etc.). We extract all of them and normalise the
        condition name to our internal snake_case format.

        Args:
            raw: The full card object from the API.

        Returns:
            List of PriceData, one per condition with available prices.
        """
        tcgplayer = raw.get("tcgplayer", {})
        prices_raw = tcgplayer.get("prices", {})

        if not prices_raw:
            return []

        # Map from API condition names to our internal condition strings
        condition_map: dict[str, str] = {
            "normal": "near_mint",
            "holofoil": "near_mint_holo",
            "reverseHolofoil": "near_mint_reverse_holo",
            "1stEditionHolofoil": "near_mint_1st_edition_holo",
            "1stEditionNormal": "near_mint_1st_edition",
            "unlimitedHolofoil": "near_mint_unlimited_holo",
        }

        results: list[PriceData] = []
        for api_condition, price_obj in prices_raw.items():
            if not isinstance(price_obj, dict):
                continue

            condition = condition_map.get(api_condition, api_condition)

            # Only create a PriceData if we have at least a market price
            market = price_obj.get("market")
            if market is None:
                continue

            results.append(
                PriceData(
                    condition=condition,
                    price_market=Decimal(str(market)) if market is not None else None,
                    price_low=Decimal(str(v)) if (v := price_obj.get("low")) is not None else None,
                    price_mid=Decimal(str(v)) if (v := price_obj.get("mid")) is not None else None,
                    price_high=Decimal(str(v))
                    if (v := price_obj.get("high")) is not None
                    else None,
                )
            )

        return results
