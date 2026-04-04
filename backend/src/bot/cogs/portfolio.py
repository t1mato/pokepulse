from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from src.database import get_db
from src.services.portfolio_service import add_to_portfolio, get_portfolio, remove_from_portfolio
from src.services.search_service import CardNotFoundError, search_cards

if TYPE_CHECKING:
    from src.bot.main import PokePulseBot


def _format_gain_loss(gain_loss: Decimal | None, pct: float | None) -> str:
    """Format gain/loss for display with color emoji."""
    if gain_loss is None:
        return "N/A"
    sign = "+" if gain_loss >= 0 else ""
    emoji = "🟢" if gain_loss >= 0 else "🔴"
    pct_str = f" ({sign}{pct:.1f}%)" if pct is not None else ""
    return f"{emoji} {sign}${gain_loss:.2f}{pct_str}"


class PortfolioCog(commands.Cog):
    """Cog providing /portfolio add/view/remove commands."""

    def __init__(self, bot: PokePulseBot) -> None:
        self.bot = bot

    portfolio_group = app_commands.Group(
        name="portfolio",
        description="Manage your card collection tracker.",
    )

    @portfolio_group.command(name="add", description="Add a card to your portfolio.")
    @app_commands.describe(
        card_name="Name of the card",
        quantity="Number of copies (default: 1)",
        purchase_price="What you paid per card (optional)",
    )
    @app_commands.checks.cooldown(1, 5.0, key=lambda i: i.user.id)
    async def portfolio_add(
        self,
        interaction: discord.Interaction,
        card_name: str,
        quantity: int = 1,
        purchase_price: float | None = None,
    ) -> None:
        """Add a card to the user's portfolio."""
        await interaction.response.defer(ephemeral=True)

        try:
            async with get_db() as db:
                matches = await search_cards(db, card_name, limit=1)
        except CardNotFoundError:
            await interaction.followup.send(
                f"❌ No cards found matching **{card_name}**.",
                ephemeral=True,
            )
            return

        card = matches[0].card
        price_decimal = Decimal(str(purchase_price)) if purchase_price is not None else None

        try:
            async with get_db() as db:
                await add_to_portfolio(
                    db=db,
                    discord_user_id=str(interaction.user.id),
                    card_id=card.id,
                    quantity=quantity,
                    purchase_price=price_decimal,
                )
        except Exception:
            await interaction.followup.send(
                "⚠️ Failed to add card to portfolio. Please try again.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title=f"✅ Added to Portfolio",
            description=f"**{card.name}** × {quantity}",
            color=discord.Color.green(),
        )
        if price_decimal:
            embed.add_field(name="Purchase Price", value=f"${price_decimal:.2f}/ea", inline=True)
            embed.add_field(
                name="Total Cost",
                value=f"${price_decimal * quantity:.2f}",
                inline=True,
            )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @portfolio_group.command(name="view", description="View your card portfolio and total value.")
    @app_commands.checks.cooldown(1, 10.0, key=lambda i: i.user.id)
    async def portfolio_view(self, interaction: discord.Interaction) -> None:
        """Display the user's portfolio with current valuations."""
        await interaction.response.defer(ephemeral=True)

        try:
            async with get_db() as db:
                summary = await get_portfolio(db, str(interaction.user.id))
        except Exception:
            await interaction.followup.send(
                "⚠️ Failed to load portfolio. Please try again.",
                ephemeral=True,
            )
            return

        if summary.card_count == 0:
            await interaction.followup.send(
                "Your portfolio is empty. Use **/portfolio add** to start tracking cards.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title=f"💼 {interaction.user.display_name}'s Portfolio",
            color=discord.Color.blue(),
        )

        embed.add_field(
            name="Total Value",
            value=f"**${summary.total_value:.2f}**",
            inline=True,
        )
        embed.add_field(name="Cards", value=str(summary.card_count), inline=True)

        if summary.total_gain_loss is not None:
            embed.add_field(
                name="Total Gain/Loss",
                value=_format_gain_loss(summary.total_gain_loss, summary.gain_loss_pct),
                inline=True,
            )

        # Show top 5 most valuable entries
        sorted_entries = sorted(
            summary.entries,
            key=lambda e: e.current_value or Decimal("0"),
            reverse=True,
        )[:5]

        if sorted_entries:
            lines = []
            for e in sorted_entries:
                name = e.card.name if e.card else "Unknown"
                val = f"${e.current_value:.2f}" if e.current_value else "N/A"
                gl = (
                    _format_gain_loss(e.gain_loss, e.gain_loss_pct)
                    if e.gain_loss is not None
                    else ""
                )
                lines.append(f"• **{name}** × {e.entry.quantity} — {val} {gl}")
            embed.add_field(
                name="Top Holdings",
                value="\n".join(lines),
                inline=False,
            )

        await interaction.followup.send(embed=embed, ephemeral=True)

    @portfolio_group.command(name="remove", description="Remove a card from your portfolio.")
    @app_commands.describe(card_name="Name of the card to remove")
    async def portfolio_remove(
        self, interaction: discord.Interaction, card_name: str
    ) -> None:
        """Remove a portfolio entry by card name."""
        await interaction.response.defer(ephemeral=True)

        async with get_db() as db:
            summary = await get_portfolio(db, str(interaction.user.id))

        if not summary.entries:
            await interaction.followup.send("Your portfolio is empty.", ephemeral=True)
            return

        # Find entries matching the card name
        matching = [
            e
            for e in summary.entries
            if e.card and card_name.lower() in e.card.name.lower()
        ]

        if not matching:
            await interaction.followup.send(
                f"❌ No portfolio entry found for **{card_name}**.",
                ephemeral=True,
            )
            return

        # Remove the first match
        entry = matching[0]
        async with get_db() as db:
            removed = await remove_from_portfolio(
                db, entry.entry.id, str(interaction.user.id)
            )

        if removed:
            card_name_display = entry.card.name if entry.card else "Unknown"
            await interaction.followup.send(
                f"✅ Removed **{card_name_display}** from your portfolio.",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "❌ Failed to remove entry. Please try again.",
                ephemeral=True,
            )

    @portfolio_add.autocomplete("card_name")
    @portfolio_remove.autocomplete("card_name")
    async def portfolio_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        """Autocomplete card names for portfolio commands."""
        if len(current) < 2:
            return []
        try:
            from src.services.search_service import autocomplete_cards
            async with get_db() as db:
                suggestions = await autocomplete_cards(db, current, limit=25)
            return [app_commands.Choice(name=s, value=s) for s in suggestions]
        except Exception:
            return []


async def setup(bot: PokePulseBot) -> None:
    """Called by bot.load_extension() to register this cog."""
    await bot.add_cog(PortfolioCog(bot))
