from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

import discord
from discord import app_commands
from discord.ext import commands

from src.config import get_settings
from src.database import get_db
from src.services.alert_service import (
    ALERT_ABOVE,
    ALERT_ANOMALY,
    ALERT_BELOW,
    ALERT_PRICE_DROP,
    ALERT_PRICE_SPIKE,
    AlertError,
    TooManyAlertsError,
    create_alert,
    deactivate_alert,
    get_user_alerts,
)
from src.services.search_service import CardNotFoundError, search_cards

if TYPE_CHECKING:
    from src.bot.main import PokePulseBot


class UntrackSelectView(discord.ui.View):
    """A view for choosing which alert to remove via /untrack."""

    def __init__(self, alerts: list, cards: dict) -> None:
        super().__init__(timeout=30)
        options = []
        for a in alerts[:25]:
            card_name = cards.get(str(a.card_id), "Unknown Card")
            options.append(
                discord.SelectOption(
                    label=f"{card_name} — {a.alert_type}",
                    description=(
                        f"Threshold: ${a.threshold:.2f}" if a.threshold else "No threshold"
                    ),
                    value=str(a.id),
                )
            )

        select = discord.ui.Select(placeholder="Choose an alert to remove...", options=options)
        select.callback = self._on_select
        self.add_item(select)
        self._alerts = {str(a.id): a for a in alerts}

    async def _on_select(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer()
        alert_id_str = interaction.data["values"][0]
        import uuid

        alert = self._alerts.get(alert_id_str)
        if not alert:
            await interaction.followup.send("Alert not found.", ephemeral=True)
            return

        async with get_db() as db:
            removed = await deactivate_alert(db, uuid.UUID(alert_id_str), str(interaction.user.id))

        if removed:
            await interaction.followup.edit_message(
                interaction.message.id,
                content="✅ Alert removed.",
                view=None,
            )
        else:
            await interaction.followup.send("❌ Couldn't remove that alert.", ephemeral=True)
        self.stop()


class TrackCog(commands.Cog):
    """Cog providing /track and /untrack commands."""

    def __init__(self, bot: PokePulseBot) -> None:
        self.bot = bot

    @app_commands.command(name="track", description="Get alerted when a card's price changes.")
    @app_commands.describe(
        card_name="Name of the card to track",
        alert_type="Type of alert to create",
        threshold="Target price (required for 'below' and 'above' alert types)",
    )
    @app_commands.choices(
        alert_type=[
            app_commands.Choice(name="Price Drop (>5%)", value=ALERT_PRICE_DROP),
            app_commands.Choice(name="Price Spike (>10%)", value=ALERT_PRICE_SPIKE),
            app_commands.Choice(name="Below price ($)", value=ALERT_BELOW),
            app_commands.Choice(name="Above price ($)", value=ALERT_ABOVE),
            app_commands.Choice(name="Anomaly (ML-detected)", value=ALERT_ANOMALY),
        ]
    )
    @app_commands.checks.cooldown(1, 5.0, key=lambda i: i.user.id)
    async def track(
        self,
        interaction: discord.Interaction,
        card_name: str,
        alert_type: str = ALERT_PRICE_DROP,
        threshold: float | None = None,
    ) -> None:
        """Slash command: /track <card_name> [alert_type] [threshold]."""
        await interaction.response.defer(ephemeral=True)
        settings = get_settings()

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

        # Create the alert
        threshold_decimal = Decimal(str(threshold)) if threshold is not None else None
        try:
            async with get_db() as db:
                alert = await create_alert(
                    db=db,
                    discord_user_id=str(interaction.user.id),
                    card_id=card.id,
                    alert_type=alert_type,
                    threshold=threshold_decimal,
                )
                # Count active alerts for the embed
                user_alerts = await get_user_alerts(db, str(interaction.user.id))
                active_count = len(user_alerts)

        except TooManyAlertsError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return
        except AlertError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return

        from src.bot.embeds.price_embed import build_track_embed

        embed = build_track_embed(
            card_name=card.name,
            alert_type=alert_type,
            threshold=threshold_decimal,
            active_alert_count=active_count,
            max_alerts=settings.max_alerts_per_user,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)

    @app_commands.command(name="untrack", description="Remove a price alert.")
    @app_commands.checks.cooldown(1, 5.0, key=lambda i: i.user.id)
    async def untrack(self, interaction: discord.Interaction) -> None:
        """Slash command: /untrack — shows active alerts in a select menu."""
        await interaction.response.defer(ephemeral=True)

        async with get_db() as db:
            alerts = await get_user_alerts(db, str(interaction.user.id))

        if not alerts:
            await interaction.followup.send(
                "You have no active alerts. Use /track to add one.",
                ephemeral=True,
            )
            return

        # Load card names for display
        from sqlalchemy import select as sql_select
        from src.models.card import Card

        card_ids = [a.card_id for a in alerts]
        async with get_db() as db:
            card_result = await db.execute(sql_select(Card).where(Card.id.in_(card_ids)))
            cards_map = {str(c.id): c.name for c in card_result.scalars().all()}

        view = UntrackSelectView(alerts, cards_map)
        await interaction.followup.send(
            f"You have **{len(alerts)}** active alert(s). Select one to remove:",
            view=view,
            ephemeral=True,
        )

    @track.autocomplete("card_name")
    async def track_autocomplete(
        self,
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        """Autocomplete card names for /track."""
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
    await bot.add_cog(TrackCog(bot))
