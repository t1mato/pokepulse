from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_db
from src.services.price_service import get_trending_cards

router = APIRouter(prefix="/trending", tags=["trending"])


class TrendingCardResponse(BaseModel):
    """A price mover in the trending feed."""

    card_id: uuid.UUID
    current_price: Decimal | None
    old_price: Decimal | None
    pct_change: float | None


@router.get("", response_model=list[TrendingCardResponse])
async def get_trending(
    limit: int = 10,
    hours: int = 24,
    db: AsyncSession = Depends(get_db),
) -> list[TrendingCardResponse]:
    """Return the top price movers in the last N hours."""
    rows = await get_trending_cards(db, limit=limit, hours=hours)
    return [
        TrendingCardResponse(
            card_id=row["card_id"],
            current_price=row["current_price"],
            old_price=row["old_price"],
            pct_change=float(row["pct_change"]) if row["pct_change"] is not None else None,
        )
        for row in rows
    ]
