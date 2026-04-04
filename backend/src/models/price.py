from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import Date, ForeignKey, Index, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from src.database import Base

if TYPE_CHECKING:
    from src.models.card import Card


class PriceSnapshot(Base):
    """A single price observation scraped from one source at one point in time.

    Every scrape run inserts a new row per card per source. This raw history
    is rolled up nightly into price_daily for efficient charting. The
    `scraped_at` index supports both range queries and the cleanup job.

    The primary query pattern is: card_id + source + scraped_at DESC
    to get the latest price for a given card from a given source.
    """

    __tablename__ = "price_snapshots"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    card_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cards.id"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(50), nullable=False)  # "tcgplayer", "ebay"
    condition: Mapped[str] = mapped_column(String(30), default="near_mint")
    price_market: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_low: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_mid: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_high: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    currency: Mapped[str] = mapped_column(String(3), default="USD")
    scraped_at: Mapped[str] = mapped_column(
        TIMESTAMP(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    card: Mapped[Card] = relationship("Card", back_populates="price_snapshots", lazy="noload")

    __table_args__ = (
        # Primary query pattern: latest price for a card from a source
        Index("ix_price_snapshots_card_source_time", "card_id", "source", "scraped_at"),
        # Cleanup job: delete snapshots older than N days
        Index("ix_price_snapshots_scraped_at", "scraped_at"),
    )

    def __repr__(self) -> str:
        return f"<PriceSnapshot card={self.card_id} source={self.source!r} price={self.price_market}>"


class PriceDaily(Base):
    """Daily OHLCV aggregate rolled up from price_snapshots.

    This table is what powers the price charts — querying raw snapshots for
    a 90-day chart would be expensive. Instead, the nightly job rolls up all
    snapshots from each day into open/close/high/low/avg + volume count.

    The UNIQUE constraint on (card_id, source, condition, date) allows an
    INSERT ... ON CONFLICT DO UPDATE (upsert) so the job is idempotent.
    """

    __tablename__ = "price_daily"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    card_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cards.id"), nullable=False
    )
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    condition: Mapped[str] = mapped_column(String(30), default="near_mint")
    date: Mapped[str] = mapped_column(Date, nullable=False)
    price_open: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_close: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_high: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_low: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    price_avg: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    volume: Mapped[int | None] = mapped_column(Integer)  # number of snapshots that day
    created_at: Mapped[str] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        # Upsert key — one row per card/source/condition/date
        UniqueConstraint("card_id", "source", "condition", "date", name="uq_price_daily"),
    )

    def __repr__(self) -> str:
        return f"<PriceDaily card={self.card_id} date={self.date} avg={self.price_avg}>"


class PriceForecast(Base):
    """ML model output: predicted prices for future dates.

    Both Prophet and ARIMA predictions are stored here with their model type.
    The forecast service compares recent MAPE and surfaces the better model
    to users. Confidence intervals (lower/upper bound) are used by the
    anomaly detector to flag when actual prices fall outside expected range.
    """

    __tablename__ = "price_forecasts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    card_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cards.id"), nullable=False
    )
    model_type: Mapped[str] = mapped_column(String(30), nullable=False)  # "prophet", "arima"
    forecast_date: Mapped[str] = mapped_column(Date, nullable=False)
    predicted_price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    lower_bound: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    upper_bound: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))  # 0.0 to 1.0
    generated_at: Mapped[str] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )

    # Relationships
    card: Mapped[Card] = relationship("Card", back_populates="price_forecasts", lazy="noload")

    __table_args__ = (
        Index("ix_price_forecasts_card_date", "card_id", "forecast_date"),
    )

    def __repr__(self) -> str:
        return (
            f"<PriceForecast card={self.card_id} model={self.model_type!r}"
            f" date={self.forecast_date} predicted={self.predicted_price}>"
        )
