from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, Index, Numeric, String
from sqlalchemy.dialects.postgresql import TIMESTAMP, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from src.database import Base

if TYPE_CHECKING:
    from src.models.card import Card


class UserAlert(Base):
    """A price alert subscription created by a Discord user.

    When the alert evaluation job runs after each scrape, it checks all
    active alerts and DMs users whose threshold has been crossed. The
    `last_triggered` timestamp prevents duplicate notifications — an alert
    is only re-triggered after the price recovers and crosses the threshold
    again (or after a cooldown period).

    Alert types:
        price_drop   — any drop > 5% vs previous snapshot
        price_spike  — any spike > 10% vs previous snapshot
        below        — price drops below `threshold` value
        above        — price rises above `threshold` value
        anomaly      — ML model flags unexpected movement (no threshold needed)
    """

    __tablename__ = "user_alerts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    discord_user_id: Mapped[str] = mapped_column(String(50), nullable=False)
    card_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("cards.id"), nullable=False
    )
    alert_type: Mapped[str] = mapped_column(String(30), nullable=False)
    # threshold is NULL for "price_drop", "price_spike", and "anomaly" types
    threshold: Mapped[float | None] = mapped_column(Numeric(10, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_triggered: Mapped[str | None] = mapped_column(TIMESTAMP(timezone=True))
    created_at: Mapped[str] = mapped_column(
        TIMESTAMP(timezone=True), server_default=func.now()
    )

    # Relationships
    card: Mapped[Card] = relationship("Card", back_populates="user_alerts", lazy="noload")

    __table_args__ = (
        Index("ix_user_alerts_discord_user_id", "discord_user_id"),
        Index("ix_user_alerts_card_id", "card_id"),
        Index("ix_user_alerts_is_active", "is_active"),
    )

    def __repr__(self) -> str:
        return (
            f"<UserAlert user={self.discord_user_id} card={self.card_id}"
            f" type={self.alert_type!r} active={self.is_active}>"
        )
