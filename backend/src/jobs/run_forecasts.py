from __future__ import annotations

from datetime import date, timedelta

import structlog
from sqlalchemy import select

from src.database import get_db
from src.models.card import Card
from src.models.price import PriceDaily
from src.services.forecast_service import (
    MIN_HISTORY_DAYS,
    run_arima_forecast,
    run_prophet_forecast,
    save_forecasts,
    select_best_forecast,
)

logger = structlog.get_logger(__name__)


async def run_forecast_job() -> None:
    """Train Prophet + ARIMA models for all cards with sufficient history.

    Runs every 6 hours. Only trains models for cards with 30+ days of
    price_daily history (the MIN_HISTORY_DAYS threshold). Cards below
    this threshold are silently skipped — the /forecast command handles
    the cold-start UX.

    Per-card process:
      1. Check if the card has enough history
      2. Run Prophet forecast (7-day horizon)
      3. Run ARIMA forecast as baseline
      4. Pick the model with lower MAPE
      5. Save predictions to price_forecasts table

    Training is CPU-bound (Prophet uses Stan under the hood), so this
    job can take several minutes for a large catalog. The max_instances=1
    setting in scheduler.py prevents overlapping runs.
    """
    log = logger.bind(job="run_forecasts")
    log.info("forecast_job.started")

    eligible_count = 0
    trained_count = 0
    skipped_count = 0

    try:
        async with get_db() as db:
            # Find cards with enough daily history for forecasting
            cutoff = date.today() - timedelta(days=MIN_HISTORY_DAYS)
            stmt = (
                select(Card.id)
                .join(
                    PriceDaily,
                    PriceDaily.card_id == Card.id,
                )
                .where(
                    PriceDaily.source == "tcgplayer",
                    PriceDaily.condition == "near_mint",
                    PriceDaily.date >= cutoff,
                )
                .group_by(Card.id)
                .having(
                    # COUNT DISTINCT dates >= MIN_HISTORY_DAYS
                    select(PriceDaily.id)
                    .where(
                        PriceDaily.card_id == Card.id,
                        PriceDaily.date >= cutoff,
                    )
                    .correlate(Card)
                    .scalar_subquery()
                    >= MIN_HISTORY_DAYS
                )
            )
            result = await db.execute(stmt)
            card_ids = [row[0] for row in result]
            eligible_count = len(card_ids)
            log.info("forecast_job.eligible_cards", count=eligible_count)

            for card_id in card_ids:
                try:
                    prophet = await run_prophet_forecast(db, card_id)
                    arima = await run_arima_forecast(db, card_id)
                    best = select_best_forecast(prophet, arima)

                    if best.sufficient_data:
                        await save_forecasts(db, best)
                        trained_count += 1
                    else:
                        skipped_count += 1

                except Exception as e:
                    skipped_count += 1
                    log.warning(
                        "forecast_job.card_failed",
                        card_id=str(card_id),
                        error=str(e),
                    )

    except Exception as e:
        log.error("forecast_job.failed", error=str(e))
        raise

    log.info(
        "forecast_job.complete",
        eligible=eligible_count,
        trained=trained_count,
        skipped=skipped_count,
    )
