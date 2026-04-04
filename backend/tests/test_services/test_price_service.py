"""Tests for price_service.py business logic.

Uses an in-memory SQLite-compatible test setup via the conftest.py fixtures.
These tests cover the aggregation logic and change calculation without
requiring a running PostgreSQL instance.

Note: Some tests are marked xfail for PostgreSQL-specific features
(pg_trgm, WINDOW functions) that don't work on SQLite.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.card import Card, CardSet
from src.models.price import PriceSnapshot
from src.services.price_service import (
    CurrentPrice,
    get_7day_range,
    get_latest_price,
    save_price_snapshot,
)


async def _create_test_card(db: AsyncSession) -> Card:
    """Helper: create a minimal card for testing."""
    card_set = CardSet(
        id=uuid.uuid4(),
        name="Test Set",
        pokemon_tcg_id="test-set-1",
    )
    db.add(card_set)

    card = Card(
        id=uuid.uuid4(),
        name="Test Pikachu",
        set_id=card_set.id,
        card_number="1",
        rarity="Common",
        pokemon_tcg_id="test-1",
    )
    db.add(card)
    await db.flush()
    return card


@pytest.mark.asyncio
async def test_save_price_snapshot_creates_row(db_session: AsyncSession):
    """save_price_snapshot() should insert a row and return the snapshot."""
    card = await _create_test_card(db_session)

    snapshot = await save_price_snapshot(
        db=db_session,
        card_id=card.id,
        source="tcgplayer",
        condition="near_mint",
        price_market=Decimal("15.00"),
        price_low=Decimal("12.00"),
        price_mid=Decimal("14.50"),
        price_high=Decimal("20.00"),
    )

    assert snapshot.id is not None
    assert snapshot.card_id == card.id
    assert snapshot.price_market == Decimal("15.00")
    assert snapshot.source == "tcgplayer"
    assert snapshot.condition == "near_mint"


@pytest.mark.asyncio
async def test_get_latest_price_returns_most_recent(db_session: AsyncSession):
    """get_latest_price() should return the newest snapshot for a card."""
    card = await _create_test_card(db_session)

    # Create two snapshots at different times
    old_snapshot = PriceSnapshot(
        id=uuid.uuid4(),
        card_id=card.id,
        source="tcgplayer",
        condition="near_mint",
        price_market=Decimal("10.00"),
        scraped_at=datetime.now(tz=timezone.utc) - timedelta(hours=48),
    )
    new_snapshot = PriceSnapshot(
        id=uuid.uuid4(),
        card_id=card.id,
        source="tcgplayer",
        condition="near_mint",
        price_market=Decimal("20.00"),
        scraped_at=datetime.now(tz=timezone.utc) - timedelta(hours=1),
    )
    db_session.add_all([old_snapshot, new_snapshot])
    await db_session.flush()

    result = await get_latest_price(db_session, card.id)

    assert result is not None
    assert result.price_market == Decimal("20.00")


@pytest.mark.asyncio
async def test_get_latest_price_calculates_24h_change(db_session: AsyncSession):
    """get_latest_price() should compute 24h change when old snapshot exists."""
    card = await _create_test_card(db_session)

    old_price = Decimal("10.00")
    new_price = Decimal("12.00")

    old_snapshot = PriceSnapshot(
        id=uuid.uuid4(),
        card_id=card.id,
        source="tcgplayer",
        condition="near_mint",
        price_market=old_price,
        scraped_at=datetime.now(tz=timezone.utc) - timedelta(hours=25),  # > 24h ago
    )
    new_snapshot = PriceSnapshot(
        id=uuid.uuid4(),
        card_id=card.id,
        source="tcgplayer",
        condition="near_mint",
        price_market=new_price,
        scraped_at=datetime.now(tz=timezone.utc) - timedelta(minutes=30),
    )
    db_session.add_all([old_snapshot, new_snapshot])
    await db_session.flush()

    result = await get_latest_price(db_session, card.id)

    assert result is not None
    assert result.change_24h == Decimal("2.00")
    assert result.change_24h_pct == pytest.approx(20.0, abs=0.1)


@pytest.mark.asyncio
async def test_get_latest_price_returns_none_when_no_data(db_session: AsyncSession):
    """get_latest_price() should return None for a card with no snapshots."""
    card = await _create_test_card(db_session)
    result = await get_latest_price(db_session, card.id)
    assert result is None


@pytest.mark.asyncio
async def test_get_7day_range_returns_min_max(db_session: AsyncSession):
    """get_7day_range() should return the 7-day high and low."""
    card = await _create_test_card(db_session)

    snapshots = [
        PriceSnapshot(
            id=uuid.uuid4(),
            card_id=card.id,
            source="tcgplayer",
            condition="near_mint",
            price_market=Decimal(str(price)),
            price_low=Decimal(str(price - 2)),
            price_high=Decimal(str(price + 5)),
            scraped_at=datetime.now(tz=timezone.utc) - timedelta(days=i),
        )
        for i, price in enumerate([10, 15, 8, 20, 12, 9, 18])
    ]
    db_session.add_all(snapshots)
    await db_session.flush()

    low, high = await get_7day_range(db_session, card.id)

    # price_low = price - 2, so min is 8 - 2 = 6
    # price_high = price + 5, so max is 20 + 5 = 25
    assert low == Decimal("6")
    assert high == Decimal("25")
