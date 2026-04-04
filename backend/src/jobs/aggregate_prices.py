from __future__ import annotations

from datetime import date, timedelta

import structlog

from src.database import get_db
from src.services.price_service import aggregate_daily_prices

logger = structlog.get_logger(__name__)


async def run_daily_aggregation(target_date: date | None = None) -> None:
    """Roll up yesterday's price snapshots into daily OHLCV rows.

    Runs at 00:05 UTC daily so it aggregates the previous day's complete data.
    The 5-minute offset ensures any scrapers that ran just before midnight
    have finished writing their snapshots before we aggregate.

    This job is idempotent — re-running it is safe. The upsert in
    price_service.aggregate_daily_prices() uses ON CONFLICT DO UPDATE.

    Args:
        target_date: Override the date to aggregate (default: yesterday).
                     Useful for manual backfill runs.
    """
    log = logger.bind(job="daily_aggregation")

    if target_date is None:
        target_date = date.today() - timedelta(days=1)

    log.info("daily_aggregation.started", date=str(target_date))

    try:
        async with get_db() as db:
            rows = await aggregate_daily_prices(db, target_date)
            log.info("daily_aggregation.complete", rows_upserted=rows, date=str(target_date))
    except Exception as e:
        log.error("daily_aggregation.failed", date=str(target_date), error=str(e))
        raise
