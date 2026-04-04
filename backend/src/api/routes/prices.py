from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_db
from src.services.price_service import get_latest_price, get_price_history

router = APIRouter(prefix="/prices", tags=["prices"])


class CurrentPriceResponse(BaseModel):
    """API response for the latest price of a card."""

    card_id: uuid.UUID
    source: str
    condition: str
    price_market: Decimal | None
    price_low: Decimal | None
    price_high: Decimal | None
    change_24h: Decimal | None
    change_24h_pct: float | None


class PriceHistoryResponse(BaseModel):
    """API response for historical price data."""

    card_id: uuid.UUID
    source: str
    condition: str
    dates: list[str]
    prices: list[Decimal | None]


@router.get("/{card_id}/current", response_model=CurrentPriceResponse)
async def get_current_price(
    card_id: uuid.UUID,
    source: str = "tcgplayer",
    condition: str = "near_mint",
    db: AsyncSession = Depends(get_db),
) -> CurrentPriceResponse:
    """Get the latest price for a card from a specific source."""
    price = await get_latest_price(db, card_id, source=source, condition=condition)
    if not price:
        raise HTTPException(status_code=404, detail="No price data found for this card.")
    return CurrentPriceResponse(
        card_id=price.card_id,
        source=price.source,
        condition=price.condition,
        price_market=price.price_market,
        price_low=price.price_low,
        price_high=price.price_high,
        change_24h=price.change_24h,
        change_24h_pct=price.change_24h_pct,
    )


@router.get("/{card_id}/history", response_model=PriceHistoryResponse)
async def get_history(
    card_id: uuid.UUID,
    source: str = "tcgplayer",
    condition: str = "near_mint",
    days: int = 30,
    db: AsyncSession = Depends(get_db),
) -> PriceHistoryResponse:
    """Get daily price history for charting (up to 365 days)."""
    if days > 365:
        raise HTTPException(status_code=400, detail="Maximum 365 days of history.")
    history = await get_price_history(db, card_id, source=source, condition=condition, days=days)
    return PriceHistoryResponse(
        card_id=card_id,
        source=source,
        condition=condition,
        dates=[str(d) for d in history.dates],
        prices=history.prices,
    )
