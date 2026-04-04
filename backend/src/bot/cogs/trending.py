from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands
from sqlalchemy import select as sql_select

from src.database import get_db
from src.models.card import Card
from src.services.price_service import get_trending_cards

if TYPE_CHECKING:
    from src.bot.main import PokePulseBot


class TrendingCog(commands.Cog):
    """Cog providing the /trending command."""

    def __init__(self, bot: PokePulseBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="trending",
        description="See the top 10 biggest price movers in the last 24 hours.",
    )
    @app_commands.checks.cooldown(1, 10.0, key=lambda i: i.user.id)
    async def trending(self, interaction: discord.Interaction) -> None:
        """Slash command: /trending.

        Fetches the top 10 cards by absolute price change percentage
        in the last 24 hours and displays them in a gold embed.
        """
        await interaction.response.defer()

        try:
            async with get_db() as db:
                movers = await get_trending_cards(db, limit=10, hours=24)

                if not movers:
                    await interaction.followup.send(
                        "📊 No price movement data yet — check back after the first price "
                        "scrape runs (within 30 minutes of startup).",
                    )
                    return

                # Fetch card names for the movers
                card_ids = [row["card_id"] for row in movers]
                card_result = await db.execute(
                    sql_select(Card).where(Card.id.in_(card_ids))
                )
                cards_map = {str(c.id): c.name for c in card_result.scalars().all()}

        except Exception:
            await interaction.followup.send(
                "⚠️ Failed to fetch trending data. Please try again.",
                ephemeral=True,
            )
            return

        from src.bot.embeds.price_embed import build_trending_embed

        embed = build_trending_embed(movers, cards_map)
        await interaction.followup.send(embed=embed)


async def setup(bot: PokePulseBot) -> None:
    """Called by bot.load_extension() to register this cog."""
    await bot.add_cog(TrendingCog(bot))
