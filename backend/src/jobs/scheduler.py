from __future__ import annotations

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from src.config import get_settings

logger = structlog.get_logger(__name__)


def create_scheduler() -> AsyncIOScheduler:
    """Create and configure the APScheduler instance.

    All jobs are registered here with their triggers. The scheduler is
    started in bot/main.py alongside the Discord bot and FastAPI server.

    AsyncIOScheduler is key: it integrates with the running asyncio event
    loop rather than spawning its own threads. This means jobs can use
    `async/await` and share the same DB connection pool as the rest of the app.

    Schedule:
        - Price scrape: every 30 minutes (configurable via env var)
        - Full catalog sync: daily at 3 AM UTC
        - Daily aggregation: midnight UTC
        - Forecast run: every 6 hours
        - Alert evaluation: every 30 minutes (after price scrape)

    Returns:
        Configured AsyncIOScheduler (not yet started).
    """
    settings = get_settings()
    scheduler = AsyncIOScheduler(timezone="UTC")

    # Import jobs here to avoid circular imports at module level
    from src.jobs.scrape_prices import run_price_scrape
    from src.jobs.sync_cards import run_card_sync
    from src.jobs.aggregate_prices import run_daily_aggregation
    from src.jobs.evaluate_alerts import run_alert_evaluation
    from src.jobs.run_forecasts import run_forecast_job

    # Price scrapes — runs every N minutes (default 30)
    scheduler.add_job(
        run_price_scrape,
        trigger=IntervalTrigger(minutes=settings.price_scrape_interval_minutes),
        id="price_scrape",
        name="Scrape card prices from pokemontcg.io",
        replace_existing=True,
        max_instances=1,  # Prevent overlapping runs
        misfire_grace_time=60,  # Skip if more than 60s late
    )

    # Alert evaluation — runs right after price scrape
    # 2-minute offset to let the scrape complete before evaluating
    scheduler.add_job(
        run_alert_evaluation,
        trigger=IntervalTrigger(minutes=settings.price_scrape_interval_minutes, jitter=120),
        id="alert_evaluation",
        name="Evaluate price alerts and send DMs",
        replace_existing=True,
        max_instances=1,
    )

    # Daily card catalog sync — 3 AM UTC (low traffic time)
    scheduler.add_job(
        run_card_sync,
        trigger=CronTrigger(hour=3, minute=0),
        id="card_sync",
        name="Sync card catalog from pokemontcg.io",
        replace_existing=True,
        max_instances=1,
    )

    # Daily price aggregation — midnight UTC
    scheduler.add_job(
        run_daily_aggregation,
        trigger=CronTrigger(hour=0, minute=5),  # 5 min after midnight for safety
        id="daily_aggregation",
        name="Aggregate price snapshots into daily OHLCV",
        replace_existing=True,
        max_instances=1,
    )

    # ML forecast runs — every 6 hours
    scheduler.add_job(
        run_forecast_job,
        trigger=IntervalTrigger(hours=settings.forecast_interval_hours),
        id="forecast_run",
        name="Train Prophet/ARIMA models and update price_forecasts",
        replace_existing=True,
        max_instances=1,
    )

    logger.info(
        "scheduler.configured",
        price_scrape_interval_minutes=settings.price_scrape_interval_minutes,
        forecast_interval_hours=settings.forecast_interval_hours,
    )
    return scheduler
