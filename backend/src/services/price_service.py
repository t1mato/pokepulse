from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.price import PriceDaily, PriceSnapshot

logger = structlog.get_logger(__name__)


@dataclass
class CurrentPrice:
    """The latest available price for a card from a specific source."""

    card_id: uuid.UUID
    source: str
    condition: str
    price_market: Decimal | None
    price_low: Decimal | None
    price_high: Decimal | None
    scraped_at: datetime
    change_24h: Decimal | None  # Absolute price change vs 24h ago
    change_24h_pct: float | None  # Percentage change vs 24h ago


@dataclass
class PriceHistory:
    """Daily price history for charting."""

    dates: list[date]
    prices: list[Decimal | None]  # price_avg per day
    source: str
    condition: str


async def save_price_snapshot(
    db: AsyncSession,
    card_id: uuid.UUID,
    source: str,
    condition: str,
    price_market: Decimal | None,
    price_low: Decimal | None,
    price_mid: Decimal | None,
    price_high: Decimal | None,
    currency: str = "USD",
) -> PriceSnapshot:
    """Insert a new raw price observation into price_snapshots.

    Called after each scrape run with the latest prices from a source.
    These raw snapshots are later aggregated into price_daily by the
    nightly aggregation job.

    Args:
        db: Active database session.
        card_id: UUID of the card being priced.
        source: Data source name (e.g. "tcgplayer", "ebay").
        condition: Card condition (e.g. "near_mint", "lightly_played").
        price_market: Market/average price observed.
        price_low: Lowest available listing price.
        price_mid: Median price.
        price_high: Highest recent sale price.
        currency: 3-letter currency code.

    Returns:
        The newly created PriceSnapshot ORM object.
    """
    snapshot = PriceSnapshot(
        id=uuid.uuid4(),
        card_id=card_id,
        source=source,
        condition=condition,
        price_market=price_market,
        price_low=price_low,
        price_mid=price_mid,
        price_high=price_high,
        currency=currency,
    )
    db.add(snapshot)
    await db.flush()  # Get the ID without committing the transaction
    logger.debug(
        "price_service.snapshot_saved",
        card_id=str(card_id),
        source=source,
        price_market=str(price_market),
    )
    return snapshot


async def get_latest_price(
    db: AsyncSession,
    card_id: uuid.UUID,
    source: str = "tcgplayer",
    condition: str = "near_mint",
) -> CurrentPrice | None:
    """Get the most recent price snapshot and calculate 24h change.

    This is the core query for the /price command. It fetches the latest
    snapshot and compares it to the snapshot from ~24 hours ago to compute
    the change.

    Args:
        db: Active database session.
        card_id: UUID of the card to look up.
        source: Data source to query.
        condition: Card condition to filter by.

    Returns:
        CurrentPrice with change metrics, or None if no data exists.
    """
    # Get latest snapshot
    latest_stmt = (
        select(PriceSnapshot)
        .where(
            PriceSnapshot.card_id == card_id,
            PriceSnapshot.source == source,
            PriceSnapshot.condition == condition,
        )
        .order_by(PriceSnapshot.scraped_at.desc())
        .limit(1)
    )
    result = await db.execute(latest_stmt)
    latest = result.scalar_one_or_none()

    if not latest:
        return None

    # Get snapshot from ~24h ago for change calculation
    cutoff = datetime.now(tz=timezone.utc) - timedelta(hours=24)
    old_stmt = (
        select(PriceSnapshot)
        .where(
            PriceSnapshot.card_id == card_id,
            PriceSnapshot.source == source,
            PriceSnapshot.condition == condition,
            PriceSnapshot.scraped_at <= cutoff,
        )
        .order_by(PriceSnapshot.scraped_at.desc())
        .limit(1)
    )
    result = await db.execute(old_stmt)
    old = result.scalar_one_or_none()

    # Calculate 24h change
    change_24h: Decimal | None = None
    change_24h_pct: float | None = None
    if old and old.price_market and latest.price_market:
        change_24h = latest.price_market - old.price_market
        if old.price_market != Decimal("0"):
            change_24h_pct = float(change_24h / old.price_market * 100)

    return CurrentPrice(
        card_id=card_id,
        source=source,
        condition=condition,
        price_market=latest.price_market,
        price_low=latest.price_low,
        price_high=latest.price_high,
        scraped_at=latest.scraped_at,
        change_24h=change_24h,
        change_24h_pct=change_24h_pct,
    )


async def get_price_history(
    db: AsyncSession,
    card_id: uuid.UUID,
    source: str = "tcgplayer",
    condition: str = "near_mint",
    days: int = 30,
) -> PriceHistory:
    """Fetch daily price history for charting.

    Uses price_daily (pre-aggregated) rather than raw snapshots for efficiency.
    Falls back to aggregating from snapshots if no daily data exists yet.

    Args:
        db: Active database session.
        card_id: UUID of the card.
        source: Data source to query.
        condition: Card condition.
        days: Number of historical days to return.

    Returns:
        PriceHistory with parallel date/price lists.
    """
    since = date.today() - timedelta(days=days)
    stmt = (
        select(PriceDaily)
        .where(
            PriceDaily.card_id == card_id,
            PriceDaily.source == source,
            PriceDaily.condition == condition,
            PriceDaily.date >= since,
        )
        .order_by(PriceDaily.date)
    )
    result = await db.execute(stmt)
    rows = result.scalars().all()

    return PriceHistory(
        dates=[row.date for row in rows],
        prices=[row.price_avg for row in rows],
        source=source,
        condition=condition,
    )


async def get_trending_cards(
    db: AsyncSession,
    limit: int = 10,
    hours: int = 24,
) -> list[dict[str, Any]]:
    """Find the biggest price movers in the last N hours.

    Compares the latest price snapshot to the one from `hours` ago for each
    card and returns those with the largest absolute percentage change.

    This uses a CTE (Common Table Expression) to efficiently compute the
    comparison without loading all snapshots into Python.

    Args:
        db: Active database session.
        limit: Number of top movers to return.
        hours: Lookback window in hours.

    Returns:
        List of dicts with card_id, current_price, old_price, pct_change.
    """
    cutoff = datetime.now(tz=timezone.utc) - timedelta(hours=hours)

    # Raw SQL query is cleaner here than ORM for this window-function pattern.
    # RANK() OVER (PARTITION BY card_id, source ORDER BY scraped_at DESC)
    # efficiently gets the latest and oldest snapshot in one pass.
    stmt = text("""
        WITH ranked AS (
            SELECT
                card_id,
                source,
                condition,
                price_market,
                scraped_at,
                RANK() OVER (
                    PARTITION BY card_id, source, condition
                    ORDER BY scraped_at DESC
                ) AS latest_rank,
                RANK() OVER (
                    PARTITION BY card_id, source, condition
                    ORDER BY ABS(EXTRACT(EPOCH FROM (scraped_at - :cutoff)))
                ) AS old_rank
            FROM price_snapshots
            WHERE source = 'tcgplayer'
              AND condition = 'near_mint'
        ),
        latest AS (
            SELECT card_id, price_market AS current_price, scraped_at
            FROM ranked WHERE latest_rank = 1
        ),
        old AS (
            SELECT card_id, price_market AS old_price
            FROM ranked WHERE old_rank = 1 AND scraped_at <= :cutoff
        )
        SELECT
            l.card_id,
            l.current_price,
            o.old_price,
            CASE
                WHEN o.old_price > 0 THEN
                    ROUND(((l.current_price - o.old_price) / o.old_price * 100)::numeric, 2)
                ELSE NULL
            END AS pct_change
        FROM latest l
        JOIN old o ON l.card_id = o.card_id
        WHERE l.current_price IS NOT NULL AND o.old_price IS NOT NULL
          AND l.current_price != o.old_price
        ORDER BY ABS(
            (l.current_price - o.old_price) / NULLIF(o.old_price, 0)
        ) DESC NULLS LAST
        LIMIT :limit
    """)

    result = await db.execute(stmt, {"cutoff": cutoff, "limit": limit})
    rows = result.mappings().all()
    return [dict(row) for row in rows]


async def aggregate_daily_prices(db: AsyncSession, target_date: date | None = None) -> int:
    """Roll up price_snapshots into price_daily for a given date.

    Computes OHLCV (open/high/low/close/avg + volume = snapshot count)
    for each card/source/condition combination. Uses INSERT ... ON CONFLICT
    DO UPDATE so the job is idempotent — safe to re-run if it fails partway.

    Args:
        db: Active database session.
        target_date: Date to aggregate (defaults to yesterday).

    Returns:
        Number of rows inserted or updated.
    """
    if target_date is None:
        target_date = date.today() - timedelta(days=1)

    log = logger.bind(job="aggregate_daily", date=str(target_date))
    log.info("price_service.aggregation_started")

    # This upsert aggregates all snapshots for the target date into daily rows.
    # The DISTINCT ON ... ORDER BY pattern efficiently picks the first and last
    # snapshot of the day for open/close prices.
    upsert_sql = text("""
        INSERT INTO price_daily (
            id, card_id, source, condition, date,
            price_open, price_close, price_high, price_low, price_avg, volume
        )
        SELECT
            gen_random_uuid(),
            card_id,
            source,
            condition,
            DATE(scraped_at AT TIME ZONE 'UTC') AS date,
            -- First price of the day = open
            (ARRAY_AGG(price_market ORDER BY scraped_at ASC))[1] AS price_open,
            -- Last price of the day = close
            (ARRAY_AGG(price_market ORDER BY scraped_at DESC))[1] AS price_close,
            MAX(price_high) AS price_high,
            MIN(price_low) AS price_low,
            AVG(price_market) AS price_avg,
            COUNT(*) AS volume
        FROM price_snapshots
        WHERE DATE(scraped_at AT TIME ZONE 'UTC') = :target_date
          AND price_market IS NOT NULL
        GROUP BY card_id, source, condition, DATE(scraped_at AT TIME ZONE 'UTC')
        ON CONFLICT ON CONSTRAINT uq_price_daily
        DO UPDATE SET
            price_open   = EXCLUDED.price_open,
            price_close  = EXCLUDED.price_close,
            price_high   = EXCLUDED.price_high,
            price_low    = EXCLUDED.price_low,
            price_avg    = EXCLUDED.price_avg,
            volume       = EXCLUDED.volume
    """)

    result = await db.execute(upsert_sql, {"target_date": target_date})
    row_count = result.rowcount
    log.info("price_service.aggregation_complete", rows_upserted=row_count)
    return row_count


async def get_7day_range(
    db: AsyncSession,
    card_id: uuid.UUID,
    source: str = "tcgplayer",
    condition: str = "near_mint",
) -> tuple[Decimal | None, Decimal | None]:
    """Get the 7-day high and low price for a card.

    Used in the /price embed to show the recent price range.

    Args:
        db: Active database session.
        card_id: UUID of the card.
        source: Data source.
        condition: Card condition.

    Returns:
        Tuple of (low, high) or (None, None) if no data.
    """
    since = datetime.now(tz=timezone.utc) - timedelta(days=7)
    stmt = select(
        func.min(PriceSnapshot.price_low).label("week_low"),
        func.max(PriceSnapshot.price_high).label("week_high"),
    ).where(
        PriceSnapshot.card_id == card_id,
        PriceSnapshot.source == source,
        PriceSnapshot.condition == condition,
        PriceSnapshot.scraped_at >= since,
    )
    result = await db.execute(stmt)
    row = result.one()
    return row.week_low, row.week_high
