from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.alert import UserAlert
from src.models.card import Card
from src.services.price_service import CurrentPrice

if TYPE_CHECKING:
    import discord

logger = structlog.get_logger(__name__)

# Alert type constants — matches the values stored in user_alerts.alert_type
ALERT_PRICE_DROP = "price_drop"
ALERT_PRICE_SPIKE = "price_spike"
ALERT_BELOW = "below"
ALERT_ABOVE = "above"
ALERT_ANOMALY = "anomaly"

VALID_ALERT_TYPES = {ALERT_PRICE_DROP, ALERT_PRICE_SPIKE, ALERT_BELOW, ALERT_ABOVE, ALERT_ANOMALY}


class AlertError(Exception):
    """Base exception for alert service errors."""


class TooManyAlertsError(AlertError):
    """Raised when a user tries to create more than max_alerts_per_user alerts."""


@dataclass
class AlertTrigger:
    """Represents an alert that has been triggered and needs a DM sent."""

    alert: UserAlert
    card: Card
    current_price: Decimal
    previous_price: Decimal | None
    reason: str  # Human-readable description for the DM message


async def create_alert(
    db: AsyncSession,
    discord_user_id: str,
    card_id: uuid.UUID,
    alert_type: str,
    threshold: Decimal | None = None,
) -> UserAlert:
    """Create a new price alert subscription for a Discord user.

    Enforces the 25-alert cap per user. Validates the alert type.
    Threshold is required for "below" and "above" alert types.

    Args:
        db: Active database session.
        discord_user_id: Discord user snowflake ID.
        card_id: UUID of the card to track.
        alert_type: One of the ALERT_* constants.
        threshold: Target price for "below"/"above" types.

    Returns:
        The newly created UserAlert.

    Raises:
        AlertError: If alert_type is invalid or threshold is missing.
        TooManyAlertsError: If the user already has 25 active alerts.
    """
    from src.config import get_settings

    settings = get_settings()

    if alert_type not in VALID_ALERT_TYPES:
        raise AlertError(f"Invalid alert type '{alert_type}'. Must be one of: {VALID_ALERT_TYPES}")

    if alert_type in (ALERT_BELOW, ALERT_ABOVE) and threshold is None:
        raise AlertError(f"Alert type '{alert_type}' requires a threshold price.")

    # Count active alerts for this user
    count_stmt = select(UserAlert).where(
        UserAlert.discord_user_id == discord_user_id,
        UserAlert.is_active == True,  # noqa: E712
    )
    result = await db.execute(count_stmt)
    active_count = len(result.scalars().all())

    if active_count >= settings.max_alerts_per_user:
        raise TooManyAlertsError(
            f"You have {active_count}/{settings.max_alerts_per_user} active alerts. "
            "Remove an alert with /untrack before adding more."
        )

    alert = UserAlert(
        id=uuid.uuid4(),
        discord_user_id=discord_user_id,
        card_id=card_id,
        alert_type=alert_type,
        threshold=threshold,
        is_active=True,
    )
    db.add(alert)
    await db.flush()

    logger.info(
        "alert_service.created",
        user_id=discord_user_id,
        card_id=str(card_id),
        alert_type=alert_type,
        threshold=str(threshold) if threshold else None,
    )
    return alert


async def deactivate_alert(
    db: AsyncSession,
    alert_id: uuid.UUID,
    discord_user_id: str,
) -> bool:
    """Deactivate (soft-delete) an alert.

    Args:
        db: Active database session.
        alert_id: UUID of the alert to deactivate.
        discord_user_id: Must match the alert's owner (prevents cross-user deletion).

    Returns:
        True if deactivated, False if not found or wrong owner.
    """
    stmt = select(UserAlert).where(
        UserAlert.id == alert_id,
        UserAlert.discord_user_id == discord_user_id,
        UserAlert.is_active == True,  # noqa: E712
    )
    result = await db.execute(stmt)
    alert = result.scalar_one_or_none()

    if not alert:
        return False

    alert.is_active = False
    await db.flush()
    logger.info("alert_service.deactivated", alert_id=str(alert_id), user_id=discord_user_id)
    return True


async def get_user_alerts(
    db: AsyncSession,
    discord_user_id: str,
) -> list[UserAlert]:
    """Return all active alerts for a Discord user.

    Args:
        db: Active database session.
        discord_user_id: Discord user snowflake ID.

    Returns:
        List of active UserAlert objects.
    """
    stmt = (
        select(UserAlert)
        .where(
            UserAlert.discord_user_id == discord_user_id,
            UserAlert.is_active == True,  # noqa: E712
        )
        .order_by(UserAlert.created_at.desc())
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())


def evaluate_alert(
    alert: UserAlert,
    current_price: CurrentPrice,
) -> AlertTrigger | None:
    """Check if a single alert should fire given the current price data.

    This is pure logic — no DB writes. The job that calls this function
    is responsible for updating last_triggered and dispatching DMs.

    Args:
        alert: The alert subscription to evaluate.
        current_price: Current price data including 24h change.

    Returns:
        AlertTrigger if the alert should fire, None otherwise.
    """
    if not alert.is_active:
        return None
    if current_price.price_market is None:
        return None

    market = current_price.price_market
    change_pct = current_price.change_24h_pct

    # Don't re-trigger too soon after last trigger
    if alert.last_triggered:
        last = alert.last_triggered
        if isinstance(last, str):
            last = datetime.fromisoformat(last)
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        if datetime.now(tz=timezone.utc) - last < timedelta(hours=1):
            return None

    if alert.alert_type == ALERT_BELOW:
        if alert.threshold and market < Decimal(str(alert.threshold)):
            return AlertTrigger(
                alert=alert,
                card=alert.card,
                current_price=market,
                previous_price=current_price.change_24h,
                reason=f"Price dropped below your target of ${alert.threshold:.2f}",
            )

    elif alert.alert_type == ALERT_ABOVE:
        if alert.threshold and market > Decimal(str(alert.threshold)):
            return AlertTrigger(
                alert=alert,
                card=alert.card,
                current_price=market,
                previous_price=current_price.change_24h,
                reason=f"Price rose above your target of ${alert.threshold:.2f}",
            )

    elif alert.alert_type == ALERT_PRICE_DROP:
        if change_pct is not None and change_pct <= -5.0:
            return AlertTrigger(
                alert=alert,
                card=alert.card,
                current_price=market,
                previous_price=current_price.change_24h,
                reason=f"Price dropped {abs(change_pct):.1f}% in the last 24h",
            )

    elif alert.alert_type == ALERT_PRICE_SPIKE:
        if change_pct is not None and change_pct >= 10.0:
            return AlertTrigger(
                alert=alert,
                card=alert.card,
                current_price=market,
                previous_price=current_price.change_24h,
                reason=f"Price spiked {change_pct:.1f}% in the last 24h",
            )

    return None


async def get_all_active_alerts(db: AsyncSession) -> list[UserAlert]:
    """Fetch all active alerts across all users (for the evaluation job).

    Args:
        db: Active database session.

    Returns:
        All active UserAlert rows.
    """
    stmt = select(UserAlert).where(UserAlert.is_active == True)  # noqa: E712
    result = await db.execute(stmt)
    return list(result.scalars().all())


async def mark_alert_triggered(db: AsyncSession, alert: UserAlert) -> None:
    """Update last_triggered timestamp after sending a DM.

    Args:
        db: Active database session.
        alert: The alert that was triggered.
    """
    alert.last_triggered = datetime.now(tz=timezone.utc)
    await db.flush()
