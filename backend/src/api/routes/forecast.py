from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_db
from src.models.price import PriceForecast

router = APIRouter(prefix="/forecast", tags=["forecast"])


class ForecastPoint(BaseModel):
    """A single day's forecast."""

    forecast_date: date
    predicted_price: Decimal
    lower_bound: Decimal | None
    upper_bound: Decimal | None


class ForecastResponse(BaseModel):
    """API response for card price forecast."""

    card_id: uuid.UUID
    model_type: str
    predictions: list[ForecastPoint]


@router.get("/{card_id}", response_model=ForecastResponse)
async def get_forecast(
    card_id: uuid.UUID,
    model_type: str = "prophet",
    db: AsyncSession = Depends(get_db),
) -> ForecastResponse:
    """Retrieve stored ML forecast for a card.

    Forecasts are pre-computed by the run_forecasts job every 6 hours.
    This endpoint just reads the stored predictions — no ML runs on request.
    """
    stmt = (
        select(PriceForecast)
        .where(
            PriceForecast.card_id == card_id,
            PriceForecast.model_type == model_type,
            PriceForecast.forecast_date >= date.today(),
        )
        .order_by(PriceForecast.forecast_date)
    )
    result = await db.execute(stmt)
    rows = result.scalars().all()

    if not rows:
        raise HTTPException(
            status_code=404,
            detail="No forecast available. The card may not have enough price history yet.",
        )

    return ForecastResponse(
        card_id=card_id,
        model_type=model_type,
        predictions=[
            ForecastPoint(
                forecast_date=row.forecast_date,
                predicted_price=row.predicted_price,
                lower_bound=row.lower_bound,
                upper_bound=row.upper_bound,
            )
            for row in rows
        ],
    )
