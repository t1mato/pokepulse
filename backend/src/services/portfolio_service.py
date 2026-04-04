from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.models.card import Card
from src.models.portfolio import PortfolioEntry
from src.services.price_service import get_latest_price

logger = structlog.get_logger(__name__)


@dataclass
class PortfolioEntryWithValue:
    """A portfolio entry enriched with current market value."""

    entry: PortfolioEntry
    card: Card | None
    current_price: Decimal | None
    current_value: Decimal | None  # quantity × current_price
    purchase_value: Decimal | None  # quantity × purchase_price
    gain_loss: Decimal | None  # current_value − purchase_value
    gain_loss_pct: float | None


@dataclass
class PortfolioSummary:
    """Aggregated view of a user's entire portfolio."""

    total_value: Decimal
    total_cost: Decimal | None
    total_gain_loss: Decimal | None
    gain_loss_pct: float | None
    card_count: int
    entries: list[PortfolioEntryWithValue]


async def add_to_portfolio(
    db: AsyncSession,
    discord_user_id: str,
    card_id: uuid.UUID,
    quantity: int = 1,
    purchase_price: Decimal | None = None,
    purchase_date: date | None = None,
    condition: str = "near_mint",
    notes: str | None = None,
) -> PortfolioEntry:
    """Add a card to a user's portfolio.

    Multiple entries per card are allowed (e.g. two separate purchases
    at different prices). This matches how collectors actually track lots.

    Args:
        db: Active database session.
        discord_user_id: Discord user snowflake ID.
        card_id: UUID of the card being added.
        quantity: Number of copies.
        purchase_price: What the user paid per card (optional).
        purchase_date: When they bought it (optional).
        condition: Card condition, affects which price tier is used.
        notes: Free-text notes (optional).

    Returns:
        The newly created PortfolioEntry.
    """
    entry = PortfolioEntry(
        id=uuid.uuid4(),
        discord_user_id=discord_user_id,
        card_id=card_id,
        quantity=quantity,
        purchase_price=purchase_price,
        purchase_date=purchase_date,
        condition=condition,
        notes=notes,
    )
    db.add(entry)
    await db.flush()

    logger.info(
        "portfolio_service.added",
        user_id=discord_user_id,
        card_id=str(card_id),
        quantity=quantity,
        purchase_price=str(purchase_price) if purchase_price else None,
    )
    return entry


async def remove_from_portfolio(
    db: AsyncSession,
    entry_id: uuid.UUID,
    discord_user_id: str,
) -> bool:
    """Remove a portfolio entry.

    Args:
        db: Active database session.
        entry_id: UUID of the entry to remove.
        discord_user_id: Must match entry owner.

    Returns:
        True if removed, False if not found or wrong owner.
    """
    stmt = select(PortfolioEntry).where(
        PortfolioEntry.id == entry_id,
        PortfolioEntry.discord_user_id == discord_user_id,
    )
    result = await db.execute(stmt)
    entry = result.scalar_one_or_none()

    if not entry:
        return False

    await db.delete(entry)
    await db.flush()
    logger.info("portfolio_service.removed", entry_id=str(entry_id), user_id=discord_user_id)
    return True


async def get_portfolio(
    db: AsyncSession,
    discord_user_id: str,
) -> PortfolioSummary:
    """Fetch and value a user's entire portfolio.

    Looks up the current market price for each card and computes
    gain/loss vs purchase price if available.

    Args:
        db: Active database session.
        discord_user_id: Discord user snowflake ID.

    Returns:
        PortfolioSummary with per-entry and aggregate values.
    """
    # Load all entries with their associated cards
    stmt = (
        select(PortfolioEntry)
        .where(PortfolioEntry.discord_user_id == discord_user_id)
        .order_by(PortfolioEntry.created_at.desc())
    )
    result = await db.execute(stmt)
    entries = result.scalars().all()

    enriched: list[PortfolioEntryWithValue] = []
    total_value = Decimal("0")
    total_cost = Decimal("0")
    has_cost_data = False

    for entry in entries:
        # Fetch current price for this card
        current = await get_latest_price(
            db,
            card_id=entry.card_id,
            condition=entry.condition,
        )

        current_price = current.price_market if current else None
        current_value = (
            current_price * entry.quantity if current_price is not None else None
        )
        purchase_value = (
            Decimal(str(entry.purchase_price)) * entry.quantity
            if entry.purchase_price is not None
            else None
        )

        gain_loss: Decimal | None = None
        gain_loss_pct: float | None = None
        if current_value is not None and purchase_value is not None:
            gain_loss = current_value - purchase_value
            if purchase_value != Decimal("0"):
                gain_loss_pct = float(gain_loss / purchase_value * 100)

        if current_value is not None:
            total_value += current_value
        if purchase_value is not None:
            total_cost += purchase_value
            has_cost_data = True

        # Load card details
        card_stmt = select(Card).where(Card.id == entry.card_id)
        card_result = await db.execute(card_stmt)
        card = card_result.scalar_one_or_none()

        enriched.append(
            PortfolioEntryWithValue(
                entry=entry,
                card=card,
                current_price=current_price,
                current_value=current_value,
                purchase_value=purchase_value,
                gain_loss=gain_loss,
                gain_loss_pct=gain_loss_pct,
            )
        )

    total_gain_loss: Decimal | None = None
    portfolio_gain_loss_pct: float | None = None
    if has_cost_data:
        total_gain_loss = total_value - total_cost
        if total_cost != Decimal("0"):
            portfolio_gain_loss_pct = float(total_gain_loss / total_cost * 100)

    return PortfolioSummary(
        total_value=total_value,
        total_cost=total_cost if has_cost_data else None,
        total_gain_loss=total_gain_loss,
        gain_loss_pct=portfolio_gain_loss_pct,
        card_count=len(enriched),
        entries=enriched,
    )
