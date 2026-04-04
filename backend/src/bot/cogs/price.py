from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from src.database import get_db
from src.services.price_service import get_7day_range, get_latest_price
from src.services.search_service import CardNotFoundError, autocomplete_cards, search_cards

if TYPE_CHECKING:
    from src.bot.main import PokePulseBot

# Cooldown: 5 seconds per user per command to prevent spam
COOLDOWN_RATE = 1
COOLDOWN_PER = 5.0


class CardSelectView(discord.ui.View):
    """A view containing a dropdown to disambiguate between multiple card matches.

    When a search returns multiple results (e.g. "Charizard" matches several
    different cards), we show this select menu. Once the user picks one,
    we fetch the price and edit the original message with the full embed.
    """

    def __init__(
        self,
        matches: list,
        interaction: discord.Interaction,
    ) -> None:
        super().__init__(timeout=30)
        self.selected_card = None

        options = [
            discord.SelectOption(
                label=f"{r.card.name}",
                description=f"#{r.card.card_number or '?'} · {r.card.rarity or 'Unknown rarity'}",
                value=str(r.card.id),
            )
            for r in matches[:5]  # Discord limit: 25 options, we use 5
        ]

        select = discord.ui.Select(
            placeholder="Choose a card...",
            options=options,
        )
        select.callback = self._on_select
        self.add_item(select)
        self._interaction = interaction

    async def _on_select(self, interaction: discord.Interaction) -> None:
        """Handle card selection — fetch prices and show the price embed."""
        await interaction.response.defer()
        card_id = uuid.UUID(interaction.data["values"][0])

        async with get_db() as db:
            price = await get_latest_price(db, card_id)
            week_low, week_high = await get_7day_range(db, card_id)

            if not price:
                await interaction.followup.edit_message(
                    interaction.message.id,
                    content="No price data available yet for this card.",
                    view=None,
                )
                return

            # Re-fetch card details for the embed
            from sqlalchemy import select as sql_select
            from src.models.card import Card
            from src.models.card import CardSet

            card_result = await db.execute(sql_select(Card).where(Card.id == card_id))
            card = card_result.scalar_one_or_none()

            set_name = None
            if card and card.set_id:
                set_result = await db.execute(
                    sql_select(CardSet).where(CardSet.id == card.set_id)
                )
                card_set = set_result.scalar_one_or_none()
                set_name = card_set.name if card_set else None

        from src.bot.embeds.price_embed import build_price_embed

        embed = build_price_embed(
            card_name=card.name if card else "Unknown",
            card_number=card.card_number if card else None,
            set_name=set_name,
            image_url=card.image_url if card else None,
            price_market=price.price_market,
            price_low=price.price_low,
            price_high=price.price_high,
            change_24h=price.change_24h,
            change_24h_pct=price.change_24h_pct,
            week_low=week_low,
            week_high=week_high,
            tcgplayer_id=card.tcgplayer_id if card else None,
            scraped_at=price.scraped_at if isinstance(price.scraped_at, type(None)) else None,
        )

        # Build TCGPlayer link button
        view = discord.ui.View()
        if card and card.tcgplayer_id:
            tcg_url = f"https://www.tcgplayer.com/product/{card.tcgplayer_id}"
            view.add_item(
                discord.ui.Button(
                    label="View on TCGPlayer",
                    url=tcg_url,
                    style=discord.ButtonStyle.link,
                )
            )

        await interaction.followup.edit_message(
            interaction.message.id,
            content=None,
            embed=embed,
            view=view,
        )
        self.stop()


class PriceCog(commands.Cog):
    """Cog providing the /price command."""

    def __init__(self, bot: PokePulseBot) -> None:
        self.bot = bot

    @app_commands.command(name="price", description="Look up the current price of a Pokemon card.")
    @app_commands.describe(card_name="Name of the card (e.g. 'Charizard ex', 'Pikachu')")
    @app_commands.checks.cooldown(COOLDOWN_RATE, COOLDOWN_PER, key=lambda i: i.user.id)
    async def price(self, interaction: discord.Interaction, card_name: str) -> None:
        """Slash command: /price <card_name>.

        Fuzzy-searches the card catalog and shows current TCGPlayer prices
        in a rich embed. If multiple cards match, shows a select menu.
        """
        await interaction.response.defer()

        try:
            async with get_db() as db:
                matches = await search_cards(db, card_name, limit=5)
        except CardNotFoundError:
            await interaction.followup.send(
                f"❌ No cards found matching **{card_name}**. Try a different spelling.",
                ephemeral=True,
            )
            return
        except Exception as e:
            await interaction.followup.send(
                "⚠️ Something went wrong. Please try again in a moment.",
                ephemeral=True,
            )
            return

        if len(matches) > 1 and matches[0].similarity < 0.9:
            # Multiple plausible matches — show select menu to disambiguate
            view = CardSelectView(matches, interaction)
            await interaction.followup.send(
                f"Found {len(matches)} cards matching **{card_name}**. Which one?",
                view=view,
            )
            return

        # Single clear match — fetch price directly
        card = matches[0].card
        try:
            async with get_db() as db:
                price = await get_latest_price(db, card.id)
                week_low, week_high = await get_7day_range(db, card.id)

                # Fetch set name
                set_name = None
                if card.set_id:
                    from sqlalchemy import select as sql_select
                    from src.models.card import CardSet

                    set_result = await db.execute(
                        sql_select(CardSet).where(CardSet.id == card.set_id)
                    )
                    card_set = set_result.scalar_one_or_none()
                    set_name = card_set.name if card_set else None
        except Exception as e:
            await interaction.followup.send(
                "⚠️ Failed to fetch price data. Please try again.",
                ephemeral=True,
            )
            return

        if not price:
            await interaction.followup.send(
                f"📊 **{card.name}** is in the catalog but has no price data yet. "
                "Prices are scraped every 30 minutes.",
                ephemeral=True,
            )
            return

        from src.bot.embeds.price_embed import build_price_embed

        embed = build_price_embed(
            card_name=card.name,
            card_number=card.card_number,
            set_name=set_name,
            image_url=card.image_url,
            price_market=price.price_market,
            price_low=price.price_low,
            price_high=price.price_high,
            change_24h=price.change_24h,
            change_24h_pct=price.change_24h_pct,
            week_low=week_low,
            week_high=week_high,
            tcgplayer_id=card.tcgplayer_id,
            scraped_at=None,
        )

        view = discord.ui.View()
        if card.tcgplayer_id:
            view.add_item(
                discord.ui.Button(
                    label="View on TCGPlayer",
                    url=f"https://www.tcgplayer.com/product/{card.tcgplayer_id}",
                    style=discord.ButtonStyle.link,
                )
            )

        await interaction.followup.send(embed=embed, view=view)

    @price.autocomplete("card_name")
    async def price_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        """Provide autocomplete suggestions for the card_name parameter."""
        if len(current) < 2:
            return []
        try:
            async with get_db() as db:
                suggestions = await autocomplete_cards(db, current, limit=25)
            return [app_commands.Choice(name=s, value=s) for s in suggestions]
        except Exception:
            return []

    @price.error
    async def price_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        """Handle command errors — including cooldown."""
        if isinstance(error, app_commands.CommandOnCooldown):
            await interaction.response.send_message(
                f"⏱ Slow down! Try again in {error.retry_after:.1f}s.",
                ephemeral=True,
            )


async def setup(bot: PokePulseBot) -> None:
    """Called by bot.load_extension() to register this cog."""
    await bot.add_cog(PriceCog(bot))
