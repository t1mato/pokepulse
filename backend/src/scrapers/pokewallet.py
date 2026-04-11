"""pokewallet.py — PokeWallet API scraper.

PokeWallet is the replacement for pokemontcg.io after that API moved to a paid
model. Free tier provides 100 req/hour, 1,000 req/day with TCGPlayer (USD) and
CardMarket (EUR) prices included in each card response.

Rate limit math:
    Free tier: 1,000 req/day ÷ 8 windows/day (180-min interval) = 125 req/window.
    We cap at 100 cards/window (config.price_scrape_card_limit) to stay safe.

PokeWallet API base URL and exact field names were not confirmed at implementation
time — this code mirrors the documented shape from their free-tier docs. If fields
differ, update _parse_card(), _parse_set(), and _extract_prices() accordingly.

Open question: Does GET /sets/:setCode include prices in its card list response?
If yes, catalog sync and price seeding can happen in a single pass.
If no, prices require individual GET /cards/:id calls (much more expensive).
Test with a real API key before running sync_cards in production.
"""

from __future__ import annotations

import contextlib
from decimal import Decimal
from typing import Any

import structlog
from pydantic import BaseModel

from src.scrapers.base import BaseScraper, RateLimitExceeded, ScraperError

logger = structlog.get_logger(__name__)

POKEWALLET_API_BASE = "https://api.pokewallet.io"


class SetData(BaseModel):
    """Parsed card set from the PokeWallet API."""

    pokewallet_set_id: str  # PokeWallet's own set identifier
    name: str
    series: str | None = None
    release_date: str | None = None
    total_cards: int | None = None
    set_code: str | None = None  # e.g. "sv3" — used as pokemon_tcg_id in card_sets table
    logo_url: str | None = None


class CardData(BaseModel):
    """Parsed card metadata from the PokeWallet API."""

    pokewallet_id: str  # PokeWallet's own card identifier (pk_... format)
    name: str
    pokewallet_set_id: str | None = None  # matches SetData.pokewallet_set_id
    card_number: str | None = None
    rarity: str | None = None
    card_type: str | None = None  # "Pokémon", "Trainer", "Energy"
    hp: int | None = None
    image_url: str | None = None
    tcgplayer_id: str | None = None


class PriceData(BaseModel):
    """Price snapshot parsed from the PokeWallet API response.

    PokeWallet returns TCGPlayer prices (USD) and CardMarket prices (EUR)
    in each card response. We extract both and store them as separate snapshots
    with different `source` values so the price service can compare them.
    """

    source: str  # "tcgplayer" or "cardmarket"
    condition: str
    price_market: Decimal | None = None
    price_low: Decimal | None = None
    price_mid: Decimal | None = None
    price_high: Decimal | None = None
    currency: str = "USD"


class PokeWalletScraper(BaseScraper):
    """Client for the PokeWallet API.

    Handles both card catalog sync (sets + cards) and price extraction.
    Replaces PokemonTCGScraper after pokemontcg.io moved to a paid model.

    Free tier limits: 100 req/hour, 1,000 req/day.

    Rate limit strategy:
        requests_per_second = 0.5 controls burst rate within a single run.
        The scrape job limits total cards per window (price_scrape_card_limit)
        to control daily volume independently of burst rate.
    """

    source_name = "pokewallet"
    requests_per_second = 0.5  # Conservative: stays under 100/hr if a run takes > 3 min

    def __init__(self) -> None:
        super().__init__()

    def _build_headers(self) -> dict[str, str]:
        """Return request headers with the PokeWallet API key."""
        return {"X-Api-Key": self._settings.pokewallet_api_key}

    async def scrape_card(self, pokemon_tcg_id: str) -> list[dict[str, Any]]:
        """Fetch current prices for a single card by its PokeWallet ID.

        The parameter is named `pokemon_tcg_id` to satisfy the BaseScraper
        abstract method signature, but pass the card's `pokewallet_id` value
        (stored in the `cards.pokewallet_id` column) when calling this.

        Args:
            pokemon_tcg_id: The PokeWallet card ID (stored as cards.pokewallet_id).

        Returns:
            List of price data dicts (one per condition/source), each suitable
            for inserting as a PriceSnapshot row.

        Raises:
            ScraperError: If the API returns an error after retries.
        """
        pokewallet_id = pokemon_tcg_id  # renamed for clarity inside this method
        url = f"{POKEWALLET_API_BASE}/cards/{pokewallet_id}"
        log = logger.bind(scraper=self.source_name, pokewallet_id=pokewallet_id)

        try:
            response = await self.get(url, headers=self._build_headers())
        except RateLimitExceeded:
            # Must propagate — the scheduler needs to see rate limit errors to back off
            raise
        except ScraperError:
            log.warning("pokewallet.card_fetch_failed", pokewallet_id=pokewallet_id)
            return []

        data = response.json()
        prices = self._extract_prices(data)
        log.debug("pokewallet.card_prices_fetched", count=len(prices))
        return [p.model_dump() for p in prices]

    async def fetch_all_sets(self) -> list[SetData]:
        """Fetch all available sets from PokeWallet.

        Used by sync_cards to build the card_sets table before syncing cards.

        Returns:
            List of SetData objects.
        """
        url = f"{POKEWALLET_API_BASE}/sets"
        log = logger.bind(scraper=self.source_name)

        response = await self.get(url, headers=self._build_headers())
        payload = response.json()

        # API may return a bare list or a wrapped {"data": [...]} object
        raw_sets: list[dict[str, Any]] = payload if isinstance(payload, list) else payload.get("data", [])

        sets = [self._parse_set(s) for s in raw_sets if s]
        log.info("pokewallet.sets_fetched", count=len(sets))
        return sets

    async def fetch_set_cards(
        self,
        set_code: str,
        page_size: int = 100,
    ) -> list[tuple[CardData, list[PriceData]]]:
        """Fetch all cards in a set, paginating through the results.

        Note: Whether this endpoint returns price data in the card list is an
        open question (PokeWallet docs were unclear). The returned PriceData list
        may be empty if prices require individual GET /cards/:id calls. In that
        case the price scrape job will fill in prices separately.

        Args:
            set_code: PokeWallet set code (e.g. "sv3").
            page_size: Cards per page request.

        Returns:
            List of (CardData, [PriceData]) tuples. PriceData list may be empty.
        """
        log = logger.bind(scraper=self.source_name, set_code=set_code)
        all_cards: list[tuple[CardData, list[PriceData]]] = []
        page = 1
        total: int | None = None

        while True:
            url = f"{POKEWALLET_API_BASE}/sets/{set_code}"
            params: dict[str, Any] = {"page": page, "limit": page_size}

            try:
                response = await self.get(url, headers=self._build_headers(), params=params)
            except ScraperError:
                log.warning("pokewallet.set_page_failed", set_code=set_code, page=page)
                break

            payload = response.json()
            if isinstance(payload, dict):
                card_rows: list[dict[str, Any]] = payload.get("data") or payload.get("cards") or []
                if total is None:
                    total = payload.get("total") or payload.get("totalCount")
            else:
                card_rows = payload if isinstance(payload, list) else []

            if not card_rows:
                break

            for raw in card_rows:
                card_data = self._parse_card(raw)
                prices = self._extract_prices(raw)
                all_cards.append((card_data, prices))

            log.debug(
                "pokewallet.set_page_fetched",
                set_code=set_code,
                page=page,
                fetched=len(all_cards),
                total=total,
            )

            if total is not None and len(all_cards) >= total:
                break
            if len(card_rows) < page_size:
                # Fewer results than requested means we're on the last page
                break
            page += 1

        return all_cards

    async def search_card(
        self, name: str, limit: int = 20
    ) -> list[tuple[CardData, list[PriceData]]]:
        """Search for cards by name.

        Useful for on-demand lookups (e.g. the /price Discord command) when we
        don't have a pokewallet_id cached locally yet.

        Args:
            name: Card name to search for.
            limit: Maximum number of results.

        Returns:
            List of (CardData, [PriceData]) tuples sorted by relevance.
        """
        url = f"{POKEWALLET_API_BASE}/search"
        params: dict[str, Any] = {"q": name, "limit": limit, "page": 1}
        log = logger.bind(scraper=self.source_name, query=name)

        try:
            response = await self.get(url, headers=self._build_headers(), params=params)
        except ScraperError:
            log.warning("pokewallet.search_failed", query=name)
            return []

        payload = response.json()
        card_rows: list[dict[str, Any]] = payload if isinstance(payload, list) else payload.get("data", [])
        return [(self._parse_card(raw), self._extract_prices(raw)) for raw in card_rows]

    def _parse_set(self, raw: dict[str, Any]) -> SetData:
        """Map a PokeWallet set object to SetData.

        We use set_code (e.g. "sv3") as the pokemon_tcg_id equivalent in the
        card_sets table — PokeWallet uses the same set codes as pokemontcg.io,
        so existing rows and FK relationships stay intact.
        """
        images = raw.get("images", {})
        logo_url: str | None = None
        if isinstance(images, dict):
            logo_url = images.get("logo") or images.get("symbol")
        elif isinstance(images, str):
            logo_url = images

        # PokeWallet API uses "set_code" and "set_id" (confirmed from live response)
        set_code: str | None = raw.get("set_code") or raw.get("code") or raw.get("setCode") or raw.get("ptcgoCode")
        pokewallet_set_id: str = raw.get("set_id") or raw.get("id") or ""

        return SetData(
            pokewallet_set_id=pokewallet_set_id,
            name=raw.get("name", ""),
            series=raw.get("series"),
            release_date=raw.get("release_date") or raw.get("releaseDate"),
            total_cards=raw.get("card_count") or raw.get("total") or raw.get("totalCards"),
            set_code=set_code or pokewallet_set_id or None,
            logo_url=logo_url or raw.get("logo_url"),
        )

    def _parse_card(self, raw: dict[str, Any]) -> CardData:
        """Map a PokeWallet card object to CardData.

        PokeWallet API structure (confirmed from live response):
          raw["id"]                        → pokewallet_id (pk_... format)
          raw["card_info"]["name"]         → card name
          raw["card_info"]["set_code"]     → numeric set_id (e.g. "23609") — NOT the human-readable code
          raw["card_info"]["card_number"]  → e.g. "001/108"
          raw["card_info"]["rarity"]       → e.g. "Common"
          raw["card_info"]["card_type"]    → e.g. "Grass" (energy type, not supertype)
          raw["card_info"]["hp"]           → e.g. "50.0" (string)
          raw["tcgplayer"]["url"]          → TCGPlayer product URL
        """
        card_info: dict[str, Any] = raw.get("card_info") or {}

        # Extract TCGPlayer product ID from URL if present
        tcgplayer = raw.get("tcgplayer", {})
        tcgplayer_url: str = tcgplayer.get("url", "") if isinstance(tcgplayer, dict) else ""
        tcgplayer_id: str | None = None
        if tcgplayer_url:
            parts = [p for p in tcgplayer_url.rstrip("/").split("/") if p.isdigit()]
            if parts:
                tcgplayer_id = parts[-1]

        # card_info.set_code is the numeric PokeWallet set_id (e.g. "23609"),
        # matching SetData.pokewallet_set_id — used to look up the DB set UUID
        pokewallet_set_id: str | None = card_info.get("set_code") or None

        hp: int | None = None
        hp_raw = card_info.get("hp")
        if hp_raw is not None:
            with contextlib.suppress(ValueError, TypeError):
                hp = int(float(str(hp_raw)))  # API returns "50.0" as a string

        return CardData(
            pokewallet_id=raw.get("id", ""),
            name=card_info.get("name") or raw.get("name", ""),
            pokewallet_set_id=pokewallet_set_id,
            card_number=card_info.get("card_number"),
            rarity=card_info.get("rarity"),
            card_type=card_info.get("card_type"),
            hp=hp,
            image_url=None,  # PokeWallet card list doesn't include image URLs
            tcgplayer_id=tcgplayer_id,
        )

    def _extract_prices(self, raw: dict[str, Any]) -> list[PriceData]:
        """Extract price variants from TCGPlayer and CardMarket price fields.

        PokeWallet returns prices under two top-level keys in each card object:

          raw["tcgplayer"]["prices"] → dict of condition → {low, mid, high, market, directLow}
          raw["cardmarket"]["prices"] → {averageSellPrice, lowPrice, trendPrice, avg1, avg7, avg30}

        We emit one PriceData per TCGPlayer condition variant, plus one for
        CardMarket (near_mint only, since CardMarket doesn't break out conditions
        the same way).

        Args:
            raw: The full card object from the API.

        Returns:
            List of PriceData. Empty list if no price data is present.
        """
        results: list[PriceData] = []

        # ── TCGPlayer (USD) ────────────────────────────────────────────────── #
        tcgplayer = raw.get("tcgplayer", {})
        if isinstance(tcgplayer, dict):
            tcg_prices = tcgplayer.get("prices", {})
            if isinstance(tcg_prices, dict):
                condition_map: dict[str, str] = {
                    "normal": "near_mint",
                    "holofoil": "near_mint_holo",
                    "reverseHolofoil": "near_mint_reverse_holo",
                    "1stEditionHolofoil": "near_mint_1st_edition_holo",
                    "1stEditionNormal": "near_mint_1st_edition",
                    "unlimitedHolofoil": "near_mint_unlimited_holo",
                }
                for api_condition, price_obj in tcg_prices.items():
                    if not isinstance(price_obj, dict):
                        continue
                    market = price_obj.get("market")
                    if market is None:
                        continue
                    condition = condition_map.get(api_condition, api_condition)
                    results.append(
                        PriceData(
                            source="tcgplayer",
                            condition=condition,
                            price_market=Decimal(str(market)),
                            price_low=Decimal(str(v)) if (v := price_obj.get("low")) is not None else None,
                            price_mid=Decimal(str(v)) if (v := price_obj.get("mid")) is not None else None,
                            price_high=Decimal(str(v)) if (v := price_obj.get("high")) is not None else None,
                            currency="USD",
                        )
                    )

        # ── CardMarket (EUR) ───────────────────────────────────────────────── #
        cardmarket = raw.get("cardmarket", {})
        if isinstance(cardmarket, dict):
            cm_prices = cardmarket.get("prices", {})
            if isinstance(cm_prices, dict):
                # Use averageSellPrice as market price; fall back to trendPrice
                market = cm_prices.get("averageSellPrice") or cm_prices.get("trendPrice")
                if market is not None:
                    results.append(
                        PriceData(
                            source="cardmarket",
                            condition="near_mint",
                            price_market=Decimal(str(market)),
                            price_low=Decimal(str(v)) if (v := cm_prices.get("lowPrice")) is not None else None,
                            # avg7 as mid (7-day average); avg30 as a rough high proxy
                            price_mid=Decimal(str(v)) if (v := cm_prices.get("avg7")) is not None else None,
                            price_high=Decimal(str(v)) if (v := cm_prices.get("avg30")) is not None else None,
                            currency="EUR",
                        )
                    )

        return results
