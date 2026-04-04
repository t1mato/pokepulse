from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from src.database import get_db
from src.services.search_service import CardNotFoundError, search_cards

if TYPE_CHECKING:
    from src.bot.main import PokePulseBot


class ForecastCog(commands.Cog):
    """Cog providing the /forecast command."""

    def __init__(self, bot: PokePulseBot) -> None:
        self.bot = bot

    @app_commands.command(
        name="forecast",
        description="See the 7-day ML price forecast for a card.",
    )
    @app_commands.describe(card_name="Name of the card to forecast")
    @app_commands.checks.cooldown(1, 15.0, key=lambda i: i.user.id)
    async def forecast(self, interaction: discord.Interaction, card_name: str) -> None:
        """Slash command: /forecast <card_name>.

        Fetches pre-computed Prophet/ARIMA forecast from the database,
        generates a matplotlib chart (PNG), and sends it as an attachment.

        The forecast is pre-computed by the run_forecasts job — this command
        never trains a model on-demand (too slow for a Discord interaction).
        """
        await interaction.response.defer()

        # Find the card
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

        # Fetch stored forecasts
        from sqlalchemy import select as sql_select
        from src.models.price import PriceForecast
        from src.services.price_service import get_price_history
        from datetime import date

        try:
            async with get_db() as db:
                # Get forecast data
                forecast_stmt = (
                    sql_select(PriceForecast)
                    .where(
                        PriceForecast.card_id == card.id,
                        PriceForecast.model_type == "prophet",
                        PriceForecast.forecast_date >= date.today(),
                    )
                    .order_by(PriceForecast.forecast_date)
                    .limit(7)
                )
                forecast_result = await db.execute(forecast_stmt)
                forecast_rows = forecast_result.scalars().all()

                # Get 30 days of price history
                history = await get_price_history(db, card.id, days=30)

        except Exception:
            await interaction.followup.send(
                "⚠️ Failed to load forecast data. Please try again.",
                ephemeral=True,
            )
            return

        # Cold start: no history at all
        if not history.dates:
            await interaction.followup.send(
                f"📊 **{card.name}** doesn't have enough price history yet. "
                "Check back after a few weeks of data collection.",
            )
            return

        # Not enough data for ML model
        if not forecast_rows:
            await interaction.followup.send(
                f"📊 **{card.name}** is being tracked but doesn't have 30+ days of "
                "price history yet. Forecasts require at least a month of data.\n\n"
                f"History so far: **{len(history.dates)} days**",
            )
            return

        # Build the chart
        from src.bot.embeds.chart_embed import generate_price_chart

        try:
            chart_file = generate_price_chart(
                card_name=card.name,
                history_dates=history.dates,
                history_prices=history.prices,
                forecast_dates=[row.forecast_date for row in forecast_rows],
                forecast_prices=[row.predicted_price for row in forecast_rows],
                forecast_lower=[row.lower_bound for row in forecast_rows if row.lower_bound],
                forecast_upper=[row.upper_bound for row in forecast_rows if row.upper_bound],
            )
        except Exception:
            await interaction.followup.send(
                "⚠️ Chart generation failed. Please try again.",
                ephemeral=True,
            )
            return

        # Build summary embed
        from src.services.forecast_service import _build_forecast_message
        from decimal import Decimal

        predictions = [
            (row.forecast_date, row.predicted_price, row.lower_bound, row.upper_bound)
            for row in forecast_rows
        ]
        message = _build_forecast_message(
            [(d, p, l, u) for d, p, l, u in predictions if p is not None],  # type: ignore[misc]
            mape=None,
        )

        embed = discord.Embed(
            title=f"📈 7-Day Forecast: {card.name}",
            description=message,
            color=discord.Color.purple(),
        )
        embed.set_image(url="attachment://price_chart.png")
        embed.set_footer(text="Model: Prophet · Trained every 6 hours")

        await interaction.followup.send(embed=embed, file=chart_file)

    @forecast.autocomplete("card_name")
    async def forecast_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        """Autocomplete card names for /forecast."""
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
    await bot.add_cog(ForecastCog(bot))
