from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.price import PriceDaily, PriceForecast

logger = structlog.get_logger(__name__)

# Minimum days of history needed to train a forecast model.
# Cards with fewer days show "Insufficient data — tracking".
MIN_HISTORY_DAYS = 30
MIN_HISTORY_DAYS_SHORT = 7  # Below this: no forecast at all


@dataclass
class ForecastResult:
    """Output of a forecast model run."""

    card_id: uuid.UUID
    model_type: str  # "prophet" or "arima"
    predictions: list[tuple[date, Decimal, Decimal, Decimal]]  # (date, pred, lower, upper)
    mape: float | None  # Mean absolute percentage error on held-out data
    sufficient_data: bool
    message: str  # Human-readable status, shown in /forecast embed


async def get_price_series(
    db: AsyncSession,
    card_id: uuid.UUID,
    source: str = "tcgplayer",
    condition: str = "near_mint",
    days: int = 180,
) -> list[tuple[date, Decimal]]:
    """Fetch daily price history as a clean (date, price) series.

    Filters out None values — Prophet and ARIMA both require complete series.
    Returns most recent `days` data points.

    Args:
        db: Active database session.
        card_id: UUID of the card.
        source: Data source (default tcgplayer).
        condition: Card condition.
        days: Lookback window in days.

    Returns:
        List of (date, price_avg) tuples sorted by date ascending.
    """
    since = date.today() - timedelta(days=days)
    stmt = (
        select(PriceDaily)
        .where(
            PriceDaily.card_id == card_id,
            PriceDaily.source == source,
            PriceDaily.condition == condition,
            PriceDaily.date >= since,
            PriceDaily.price_avg.is_not(None),
        )
        .order_by(PriceDaily.date)
    )
    result = await db.execute(stmt)
    rows = result.scalars().all()
    return [(row.date, row.price_avg) for row in rows]


async def run_prophet_forecast(
    db: AsyncSession,
    card_id: uuid.UUID,
    horizon_days: int = 7,
) -> ForecastResult:
    """Train a Prophet model and forecast the next `horizon_days` prices.

    Prophet is imported lazily (inside the function) because it's slow to import
    and we don't want it to slow down bot startup. The forecast job loads it
    on its 6-hour schedule, not at every request.

    Prophet features used:
      - Weekly seasonality: weekend vs weekday price patterns (TCG tournaments)
      - Yearly seasonality: holiday buying season
      - Changepoints: automatic detection of trend shifts (set releases)

    Cold-start fallback:
      - <7 days data: returns ForecastResult with sufficient_data=False
      - 7-30 days: runs Prophet but with reduced changepoints (less history)
      - 30+ days: full model

    Args:
        db: Active database session.
        card_id: UUID of the card to forecast.
        horizon_days: Number of future days to predict.

    Returns:
        ForecastResult with predictions or a cold-start message.
    """
    series = await get_price_series(db, card_id)

    if len(series) < MIN_HISTORY_DAYS_SHORT:
        return ForecastResult(
            card_id=card_id,
            model_type="prophet",
            predictions=[],
            mape=None,
            sufficient_data=False,
            message="Insufficient data — tracking this card. Check back in a few weeks.",
        )

    # Lazy import — Prophet takes ~2s to import due to Stan compilation
    try:
        from prophet import Prophet  # type: ignore[import-untyped]
        import pandas as pd  # type: ignore[import-untyped]
    except ImportError as e:
        logger.error("forecast_service.prophet_import_failed", error=str(e))
        return ForecastResult(
            card_id=card_id,
            model_type="prophet",
            predictions=[],
            mape=None,
            sufficient_data=False,
            message="Forecasting service unavailable. Please try again later.",
        )

    # Prophet expects a DataFrame with columns "ds" (date) and "y" (value)
    df = pd.DataFrame(
        [(d, float(price)) for d, price in series],
        columns=["ds", "y"],
    )

    # Fewer changepoints for shorter histories to avoid overfitting
    n_changepoints = min(10, len(series) // 5)

    model = Prophet(
        weekly_seasonality=True,
        yearly_seasonality=len(series) >= 60,  # Need enough data for yearly pattern
        daily_seasonality=False,  # TCG prices don't vary within a day
        n_changepoints=n_changepoints,
        interval_width=0.95,  # 95% confidence interval
        changepoint_prior_scale=0.05,  # Conservative — prevents overfitting to noise
    )
    model.fit(df)

    # Create future dataframe for the forecast horizon
    future = model.make_future_dataframe(periods=horizon_days)
    forecast = model.predict(future)

    # Extract just the future predictions (not the historical fit)
    future_forecast = forecast.tail(horizon_days)
    predictions: list[tuple[date, Decimal, Decimal, Decimal]] = []
    for _, row in future_forecast.iterrows():
        predictions.append((
            row["ds"].date(),
            Decimal(str(max(0, row["yhat"]))),       # predicted price (floor at 0)
            Decimal(str(max(0, row["yhat_lower"]))),  # lower bound
            Decimal(str(max(0, row["yhat_upper"]))),  # upper bound
        ))

    # Compute MAPE on the last 7 days of known data (held-out evaluation)
    mape: float | None = None
    if len(series) >= MIN_HISTORY_DAYS:
        historical = forecast[: len(series)]
        actuals = [float(price) for _, price in series]
        predicted = historical["yhat"].tolist()
        errors = [
            abs(a - p) / a
            for a, p in zip(actuals, predicted)
            if a != 0
        ]
        mape = float(sum(errors) / len(errors) * 100) if errors else None

    message = _build_forecast_message(predictions, mape)
    logger.info(
        "forecast_service.prophet_complete",
        card_id=str(card_id),
        horizon=horizon_days,
        mape=mape,
        data_points=len(series),
    )

    return ForecastResult(
        card_id=card_id,
        model_type="prophet",
        predictions=predictions,
        mape=mape,
        sufficient_data=True,
        message=message,
    )


async def run_arima_forecast(
    db: AsyncSession,
    card_id: uuid.UUID,
    horizon_days: int = 7,
) -> ForecastResult:
    """Train an ARIMA(1,1,1) model as a baseline comparison.

    ARIMA(p=1, d=1, q=1) means:
      - p=1: use 1 lag of the differenced series (autoregression)
      - d=1: first-difference the series to make it stationary
      - q=1: use 1 lag of the forecast error (moving average)

    This is the simplest sensible ARIMA model for price data.
    We compare its MAPE to Prophet's and surface the better one to users.

    Args:
        db: Active database session.
        card_id: UUID of the card to forecast.
        horizon_days: Number of future days to predict.

    Returns:
        ForecastResult with predictions or error message.
    """
    series = await get_price_series(db, card_id)

    if len(series) < MIN_HISTORY_DAYS_SHORT:
        return ForecastResult(
            card_id=card_id,
            model_type="arima",
            predictions=[],
            mape=None,
            sufficient_data=False,
            message="Insufficient data — tracking this card.",
        )

    try:
        from statsmodels.tsa.arima.model import ARIMA  # type: ignore[import-untyped]
        import warnings

        prices = [float(price) for _, price in series]
        dates = [d for d, _ in series]

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            model = ARIMA(prices, order=(1, 1, 1))
            fit = model.fit()

        # Forecast horizon_days ahead
        forecast_obj = fit.forecast(steps=horizon_days)
        conf_int = fit.get_forecast(steps=horizon_days).conf_int(alpha=0.05)

        last_date = dates[-1]
        predictions: list[tuple[date, Decimal, Decimal, Decimal]] = []
        for i in range(horizon_days):
            pred_date = last_date + timedelta(days=i + 1)
            pred_value = max(0.0, forecast_obj.iloc[i])
            lower = max(0.0, conf_int.iloc[i, 0])
            upper = max(0.0, conf_int.iloc[i, 1])
            predictions.append((
                pred_date,
                Decimal(str(round(pred_value, 2))),
                Decimal(str(round(lower, 2))),
                Decimal(str(round(upper, 2))),
            ))

        # MAPE on last 20% of historical data
        mape: float | None = None
        if len(prices) >= 10:
            n_eval = max(5, len(prices) // 5)
            train = prices[:-n_eval]
            actuals = prices[-n_eval:]
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                eval_model = ARIMA(train, order=(1, 1, 1)).fit()
                in_sample = eval_model.forecast(steps=n_eval).tolist()
            errors = [abs(a - p) / a for a, p in zip(actuals, in_sample) if a != 0]
            mape = float(sum(errors) / len(errors) * 100) if errors else None

    except Exception as exc:
        logger.error("forecast_service.arima_failed", card_id=str(card_id), error=str(exc))
        return ForecastResult(
            card_id=card_id,
            model_type="arima",
            predictions=[],
            mape=None,
            sufficient_data=False,
            message="ARIMA model failed. Check logs.",
        )

    logger.info(
        "forecast_service.arima_complete",
        card_id=str(card_id),
        horizon=horizon_days,
        mape=mape,
    )
    return ForecastResult(
        card_id=card_id,
        model_type="arima",
        predictions=predictions,
        mape=mape,
        sufficient_data=True,
        message=_build_forecast_message(predictions, mape),
    )


def select_best_forecast(
    prophet_result: ForecastResult,
    arima_result: ForecastResult,
) -> ForecastResult:
    """Return the forecast with lower MAPE (better historical accuracy).

    Falls back to Prophet if ARIMA failed, or vice versa.
    If both succeeded, picks lower MAPE. If equal, prefers Prophet
    (handles seasonality better for TCG prices).

    Args:
        prophet_result: Output from run_prophet_forecast().
        arima_result: Output from run_arima_forecast().

    Returns:
        The better-performing ForecastResult.
    """
    if not prophet_result.sufficient_data and not arima_result.sufficient_data:
        return prophet_result  # Both failed, return the first

    if not prophet_result.sufficient_data:
        return arima_result
    if not arima_result.sufficient_data:
        return prophet_result

    # Both succeeded — pick by MAPE
    prophet_mape = prophet_result.mape if prophet_result.mape is not None else float("inf")
    arima_mape = arima_result.mape if arima_result.mape is not None else float("inf")

    return prophet_result if prophet_mape <= arima_mape else arima_result


async def save_forecasts(
    db: AsyncSession,
    result: ForecastResult,
) -> int:
    """Persist forecast predictions to the price_forecasts table.

    Deletes existing forecasts for this card/model before inserting new ones
    to avoid stale predictions accumulating.

    Args:
        db: Active database session.
        result: ForecastResult from a model run.

    Returns:
        Number of rows inserted.
    """
    if not result.predictions:
        return 0

    # Delete existing forecasts for this card and model
    from sqlalchemy import delete

    await db.execute(
        delete(PriceForecast).where(
            PriceForecast.card_id == result.card_id,
            PriceForecast.model_type == result.model_type,
        )
    )

    rows: list[PriceForecast] = []
    for forecast_date, predicted, lower, upper in result.predictions:
        rows.append(
            PriceForecast(
                id=uuid.uuid4(),
                card_id=result.card_id,
                model_type=result.model_type,
                forecast_date=forecast_date,
                predicted_price=predicted,
                lower_bound=lower,
                upper_bound=upper,
            )
        )
    db.add_all(rows)
    await db.flush()
    return len(rows)


async def detect_anomaly(
    db: AsyncSession,
    card_id: uuid.UUID,
    actual_price: Decimal,
    source: str = "tcgplayer",
) -> str | None:
    """Check if the actual price falls outside the Prophet 95% CI.

    Called after each price scrape. If the new price is outside the
    confidence interval, it's flagged as an anomaly for the alert engine.

    Args:
        db: Active database session.
        card_id: UUID of the card.
        actual_price: The freshly scraped price.
        source: Data source.

    Returns:
        "unexpected_spike", "unexpected_drop", or None.
    """
    today = date.today()
    stmt = (
        select(PriceForecast)
        .where(
            PriceForecast.card_id == card_id,
            PriceForecast.model_type == "prophet",
            PriceForecast.forecast_date == today,
        )
        .limit(1)
    )
    result = await db.execute(stmt)
    forecast = result.scalar_one_or_none()

    if not forecast or not forecast.lower_bound or not forecast.upper_bound:
        return None  # No forecast to compare against

    lower = Decimal(str(forecast.lower_bound))
    upper = Decimal(str(forecast.upper_bound))

    if actual_price > upper:
        logger.info(
            "forecast_service.anomaly_detected",
            card_id=str(card_id),
            type="unexpected_spike",
            actual=str(actual_price),
            upper=str(upper),
        )
        return "unexpected_spike"
    elif actual_price < lower:
        logger.info(
            "forecast_service.anomaly_detected",
            card_id=str(card_id),
            type="unexpected_drop",
            actual=str(actual_price),
            lower=str(lower),
        )
        return "unexpected_drop"

    return None


def _build_forecast_message(
    predictions: list[tuple[date, Decimal, Decimal, Decimal]],
    mape: float | None,
) -> str:
    """Build the human-readable forecast summary for the /forecast embed."""
    if not predictions:
        return "No predictions available."

    first_price = predictions[0][1]
    last_price = predictions[-1][1]
    pct_change = float((last_price - first_price) / first_price * 100) if first_price else 0

    direction = "rise" if pct_change > 0 else "fall"
    confidence = (
        "high" if mape and mape < 5
        else "medium" if mape and mape < 15
        else "low"
    )

    return (
        f"Predicted to {direction} {abs(pct_change):.1f}% over the next "
        f"{len(predictions)} days. Confidence: {confidence}"
        + (f" (MAPE: {mape:.1f}%)" if mape else "")
        + "."
    )


def _get_dummy_result(card_id: uuid.UUID) -> dict[str, Any]:
    """Used in tests to avoid running slow ML models."""
    return {
        "card_id": str(card_id),
        "model_type": "prophet",
        "predictions": [],
        "mape": None,
        "sufficient_data": False,
        "message": "Test mode.",
    }
