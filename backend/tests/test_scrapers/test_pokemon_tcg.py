"""Tests for the pokemontcg.io scraper.

Uses respx to mock HTTP responses without hitting the real API.
The fixture data represents what the API actually returns so our
parsing logic is tested against realistic inputs.
"""

from __future__ import annotations

import json
from decimal import Decimal

import httpx
import pytest
import respx

from src.scrapers.pokemon_tcg import PokemonTCGScraper

# Fixture: A realistic API response for a single card with TCGPlayer prices
SAMPLE_CARD_RESPONSE = {
    "data": {
        "id": "sv3-125",
        "name": "Charizard ex",
        "supertype": "Pokémon",
        "hp": "330",
        "number": "125",
        "rarity": "Double Rare",
        "set": {
            "id": "sv3",
            "name": "Obsidian Flames",
            "series": "Scarlet & Violet",
            "releaseDate": "2023/08/11",
            "total": 197,
            "ptcgoCode": "OBF",
            "images": {
                "symbol": "https://images.pokemontcg.io/sv3/symbol.png",
                "logo": "https://images.pokemontcg.io/sv3/logo.png",
            },
        },
        "images": {
            "small": "https://images.pokemontcg.io/sv3/125.png",
            "large": "https://images.pokemontcg.io/sv3/125_hires.png",
        },
        "tcgplayer": {
            "url": "https://prices.tcgplayer.com/magic/obsidian-flames/charizard-ex/481745",
            "prices": {
                "holofoil": {
                    "low": 12.50,
                    "mid": 18.00,
                    "high": 35.00,
                    "market": 16.75,
                    "directLow": None,
                },
                "reverseHolofoil": {
                    "low": 8.00,
                    "mid": 11.50,
                    "high": 20.00,
                    "market": 10.25,
                    "directLow": None,
                },
            },
        },
    }
}

SAMPLE_CARDS_PAGE_RESPONSE = {
    "data": [SAMPLE_CARD_RESPONSE["data"]],
    "page": 1,
    "pageSize": 250,
    "count": 1,
    "totalCount": 1,
}


@pytest.mark.asyncio
async def test_scrape_card_returns_price_data():
    """scrape_card() should return price data for each condition variant."""
    with respx.mock:
        respx.get("https://api.pokemontcg.io/v2/cards/sv3-125").mock(
            return_value=httpx.Response(200, json=SAMPLE_CARD_RESPONSE)
        )

        async with PokemonTCGScraper() as scraper:
            prices = await scraper.scrape_card("sv3-125")

    # Should return one dict per condition (holofoil + reverseHolofoil = 2)
    assert len(prices) == 2
    conditions = {p["condition"] for p in prices}
    assert "near_mint_holo" in conditions
    assert "near_mint_reverse_holo" in conditions


@pytest.mark.asyncio
async def test_scrape_card_price_values():
    """scrape_card() should parse price values correctly."""
    with respx.mock:
        respx.get("https://api.pokemontcg.io/v2/cards/sv3-125").mock(
            return_value=httpx.Response(200, json=SAMPLE_CARD_RESPONSE)
        )

        async with PokemonTCGScraper() as scraper:
            prices = await scraper.scrape_card("sv3-125")

    holo = next(p for p in prices if p["condition"] == "near_mint_holo")
    assert holo["price_market"] == Decimal("16.75")
    assert holo["price_low"] == Decimal("12.50")
    assert holo["price_high"] == Decimal("35.00")
    assert holo["source"] == "tcgplayer"
    assert holo["currency"] == "USD"


@pytest.mark.asyncio
async def test_scrape_card_returns_empty_on_404():
    """scrape_card() should return [] gracefully when card is not found."""
    with respx.mock:
        respx.get("https://api.pokemontcg.io/v2/cards/invalid-id").mock(
            return_value=httpx.Response(404, json={"error": "not found"})
        )

        async with PokemonTCGScraper() as scraper:
            prices = await scraper.scrape_card("invalid-id")

    assert prices == []


@pytest.mark.asyncio
async def test_parse_card_extracts_metadata():
    """_parse_card() should correctly extract all metadata fields."""
    async with PokemonTCGScraper() as scraper:
        card_data = scraper._parse_card(SAMPLE_CARD_RESPONSE["data"])

    assert card_data.pokemon_tcg_id == "sv3-125"
    assert card_data.name == "Charizard ex"
    assert card_data.card_number == "125"
    assert card_data.rarity == "Double Rare"
    assert card_data.card_type == "Pokémon"
    assert card_data.hp == 330
    assert card_data.image_url == "https://images.pokemontcg.io/sv3/125.png"
    assert card_data.set_pokemon_tcg_id == "sv3"


@pytest.mark.asyncio
async def test_parse_card_extracts_tcgplayer_id():
    """_parse_card() should extract the numeric TCGPlayer product ID from the URL."""
    async with PokemonTCGScraper() as scraper:
        card_data = scraper._parse_card(SAMPLE_CARD_RESPONSE["data"])

    # URL: https://prices.tcgplayer.com/magic/obsidian-flames/charizard-ex/481745
    assert card_data.tcgplayer_id == "481745"


@pytest.mark.asyncio
async def test_extract_prices_skips_missing_market():
    """_extract_prices() should skip conditions that have no market price."""
    raw = {
        "tcgplayer": {
            "prices": {
                "normal": {"low": 1.0, "mid": 2.0, "high": 3.0, "market": None},
                "holofoil": {"low": 10.0, "mid": 15.0, "high": 20.0, "market": 14.0},
            }
        }
    }
    async with PokemonTCGScraper() as scraper:
        prices = scraper._extract_prices(raw)

    # "normal" has no market price so should be skipped
    assert len(prices) == 1
    assert prices[0].condition == "near_mint_holo"


@pytest.mark.asyncio
async def test_extract_prices_empty_when_no_tcgplayer():
    """_extract_prices() should return [] for cards with no tcgplayer data."""
    async with PokemonTCGScraper() as scraper:
        prices = scraper._extract_prices({})

    assert prices == []


@pytest.mark.asyncio
async def test_rate_limit_triggers_exception():
    """get() should raise RateLimitExceeded on a 429 response."""
    from src.scrapers.base import RateLimitExceeded

    with respx.mock:
        respx.get("https://api.pokemontcg.io/v2/cards/sv3-125").mock(
            return_value=httpx.Response(429, headers={"Retry-After": "30"})
        )

        async with PokemonTCGScraper() as scraper:
            with pytest.raises(RateLimitExceeded):
                await scraper.scrape_card("sv3-125")
