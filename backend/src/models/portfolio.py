from __future__ import annotations

import uuid
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import Date, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from src.database import Base

if TYPE_CHECKING:
    from src.models.card import Card


class PortfolioEntry(Base):
    """A card held in a user's portfolio (their collection tracker).

    Users add cards via /portfolio add with optional purchase price and date
    so the bot can calculate unrealised gain/loss. The `condition` field
    affects which price tier is used for current valuation.

    Multiple entries per user/card are allowed (representing different
    copies or purchase lots). Quantity defaults to 1.
    """

    __tablename__ = "portfolio_entries"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    discord_user_id: Mapped[str] = mapped_column(String(50), nullable=False)
    card_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cards.id"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, default=1)
    purchase_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    purchase_date: Mapped[str | None] = mapped_column(Date)
    condition: Mapped[str] = mapped_column(String(30), default="near_mint")
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[str] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    # Relationships
    card: Mapped[Card] = relationship("Card", back_populates="portfolio_entries", lazy="noload")

    __table_args__ = (
        Index("ix_portfolio_entries_discord_user_id", "discord_user_id"),
    )

    def __repr__(self) -> str:
        return (
            f"<PortfolioEntry user={self.discord_user_id} card={self.card_id}"
            f" qty={self.quantity} condition={self.condition!r}>"
        )
