from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import TYPE_CHECKING

import discord

if TYPE_CHECKING:
    from src.services.alert_service import AlertTrigger

# Embed colors
COLOR_UP = discord.Color.green()     # Price increased
COLOR_DOWN = discord.Color.red()     # Price decreased
COLOR_FLAT = discord.Color.grayed()  # No significant change
COLOR_ALERT = discord.Color.orange() # Alert trigger DM
COLOR_TRACK = discord.Color.blue()   # /track confirmation
COLOR_TRENDING = discord.Color(0xFFD700)  # Gold for /trending


def build_price_embed(
    card_name: str,
    card_number: str | None,
    set_name: str | None,
    image_url: str | None,
    price_market: Decimal | None,
    price_low: Decimal | None,
    price_high: Decimal | None,
    change_24h: Decimal | None,
    change_24h_pct: float | None,
    week_low: Decimal | None,
    week_high: Decimal | None,
    tcgplayer_id: str | None,
    scraped_at: datetime | None,
) -> discord.Embed:
    """Build the rich embed for the /price command response.

    Embed layout:
        Title: Card name + set
        Color: green (up >1%) / red (down >1%) / gray (flat)
        Thumbnail: Card image
        Fields: Market price, 24h change, 7d range, Low NM
        Footer: Source + last updated timestamp
        Buttons: "View on TCGPlayer" (added separately by the cog)

    Args:
        card_name: Display name of the card.
        card_number: Card number (e.g. "125/197").
        set_name: Set name (e.g. "Obsidian Flames").
        image_url: Card image URL for thumbnail.
        price_market: Current market price.
        price_low: Current lowest available price.
        price_high: Current highest recent sale.
        change_24h: Absolute price change in last 24h.
        change_24h_pct: Percentage change in last 24h.
        week_low: 7-day low price.
        week_high: 7-day high price.
        tcgplayer_id: TCGPlayer product ID for the "View" link.
        scraped_at: When this price was last fetched.

    Returns:
        A discord.Embed ready to send.
    """
    # Determine embed color based on price movement
    if change_24h_pct is not None:
        if change_24h_pct > 1.0:
            color = COLOR_UP
        elif change_24h_pct < -1.0:
            color = COLOR_DOWN
        else:
            color = COLOR_FLAT
    else:
        color = COLOR_FLAT

    # Build title: "Charizard ex · Obsidian Flames #125/197"
    title_parts = [card_name]
    if set_name:
        title_parts.append(set_name)
    if card_number:
        title_parts[-1] += f" #{card_number}"

    embed = discord.Embed(
        title=" · ".join(title_parts),
        color=color,
    )

    if image_url:
        embed.set_thumbnail(url=image_url)

    # Market price (main field)
    if price_market is not None:
        embed.add_field(
            name="Market Price",
            value=f"**${price_market:.2f}**",
            inline=True,
        )
    else:
        embed.add_field(name="Market Price", value="N/A", inline=True)

    # 24h change
    if change_24h is not None and change_24h_pct is not None:
        direction = "↑" if change_24h > 0 else "↓"
        sign = "+" if change_24h > 0 else ""
        embed.add_field(
            name="24h Change",
            value=f"{direction} {sign}${change_24h:.2f} ({sign}{change_24h_pct:.1f}%)",
            inline=True,
        )
    else:
        embed.add_field(name="24h Change", value="Tracking...", inline=True)

    # 7-day range
    if week_low is not None and week_high is not None:
        embed.add_field(
            name="7d Range",
            value=f"${week_low:.2f} – ${week_high:.2f}",
            inline=True,
        )

    # Low NM (cheapest available)
    if price_low is not None:
        embed.add_field(
            name="Low NM",
            value=f"${price_low:.2f}",
            inline=True,
        )

    # Footer: source + last updated
    timestamp_str = ""
    if scraped_at:
        if scraped_at.tzinfo is None:
            scraped_at = scraped_at.replace(tzinfo=timezone.utc)
        embed.timestamp = scraped_at
        timestamp_str = f" · Updated <t:{int(scraped_at.timestamp())}:R>"

    embed.set_footer(text=f"Source: TCGPlayer{timestamp_str} · /track {card_name}")

    return embed


def build_track_embed(
    card_name: str,
    alert_type: str,
    threshold: Decimal | None,
    active_alert_count: int,
    max_alerts: int,
) -> discord.Embed:
    """Build the confirmation embed for /track command.

    Args:
        card_name: Name of the card being tracked.
        alert_type: Type of alert (price_drop, below, etc.).
        threshold: Price threshold (for below/above alerts).
        active_alert_count: Number of active alerts the user now has.
        max_alerts: Maximum allowed alerts per user.

    Returns:
        A blue confirmation embed.
    """
    alert_descriptions = {
        "price_drop": "📉 Alert when price drops >5%",
        "price_spike": "📈 Alert when price spikes >10%",
        "below": f"📉 Alert when price drops below ${threshold:.2f}" if threshold else "below threshold",
        "above": f"📈 Alert when price rises above ${threshold:.2f}" if threshold else "above threshold",
        "anomaly": "🔍 Alert on unusual price movement (ML-detected)",
    }

    embed = discord.Embed(
        title=f"✅ Now tracking: {card_name}",
        description=alert_descriptions.get(alert_type, alert_type),
        color=COLOR_TRACK,
    )
    embed.add_field(
        name="Active Alerts",
        value=f"{active_alert_count}/{max_alerts}",
        inline=True,
    )
    embed.set_footer(text="Use /untrack to remove this alert.")
    return embed


def build_trending_embed(
    movers: list[dict],
    card_names: dict,
) -> discord.Embed:
    """Build the embed for /trending command.

    Args:
        movers: List of dicts from get_trending_cards().
        card_names: Map of card_id (str) → card name.

    Returns:
        Gold-colored embed with numbered list of top movers.
    """
    embed = discord.Embed(
        title="🔥 Top Price Movers — Last 24 Hours",
        color=COLOR_TRENDING,
    )

    lines = []
    for i, mover in enumerate(movers[:10], start=1):
        card_id = str(mover["card_id"])
        name = card_names.get(card_id, "Unknown Card")
        current = mover.get("current_price")
        pct = mover.get("pct_change")

        if current is None:
            continue

        direction = "↑" if (pct or 0) > 0 else "↓"
        pct_str = f"{direction} {abs(pct or 0):.1f}%" if pct is not None else ""
        lines.append(f"`{i:2}.` **{name}** — ${current:.2f} {pct_str}")

    embed.description = "\n".join(lines) if lines else "No price data available yet."
    embed.set_footer(text="Prices from TCGPlayer · /price <card> for details")
    embed.timestamp = discord.utils.utcnow()
    return embed


def build_alert_embed(trigger: AlertTrigger) -> discord.Embed:
    """Build an embed for a triggered price alert DM.

    Args:
        trigger: AlertTrigger with card, current price, and reason.

    Returns:
        Orange embed to include in the alert DM.
    """
    embed = discord.Embed(
        title=f"🔔 Price Alert Triggered",
        description=trigger.reason,
        color=COLOR_ALERT,
    )
    # Use card name if the relationship is loaded, else fall back to ID
    card_name = getattr(trigger.card, "name", None) or "Unknown Card"
    embed.add_field(name="Card", value=card_name, inline=True)
    embed.add_field(name="Current Price", value=f"${trigger.current_price:.2f}", inline=True)
    embed.timestamp = discord.utils.utcnow()
    embed.set_footer(text="Use /untrack to stop these alerts.")
    return embed
