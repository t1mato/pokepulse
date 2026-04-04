from __future__ import annotations

import asyncio
import signal
import sys

import discord
import structlog
import uvicorn
from discord.ext import commands

from src.config import get_settings

logger = structlog.get_logger(__name__)

# Module-level bot reference so evaluate_alerts.py can call fetch_user()
# without circular imports. Set when the bot is ready.
_bot_instance: PokePulseBot | None = None


def get_bot_client() -> PokePulseBot | None:
    """Return the running bot instance (used by alert DM dispatch)."""
    return _bot_instance


class PokePulseBot(commands.Bot):
    """The PokePulse Discord bot.

    Inherits from commands.Bot (which includes the app_commands tree).
    Loads all command cogs at startup and syncs slash commands with Discord.

    The bot uses guild-scoped command sync in development (instant) and
    global sync in production (up to 1 hour propagation delay).
    """

    def __init__(self) -> None:
        # Intents: what Discord events we want to receive.
        # We only need default intents (no members, no message content)
        # since we use slash commands + DMs only.
        intents = discord.Intents.default()
        intents.message_content = False  # Not needed for slash commands

        super().__init__(
            command_prefix="!",  # Unused (slash commands only), required by commands.Bot
            intents=intents,
            help_command=None,  # We implement /help ourselves
        )

    async def setup_hook(self) -> None:
        """Called after login, before the websocket connects.

        This is the right place to load cogs and sync commands because
        the bot is authenticated but not yet processing events.
        """
        # Load all cogs
        cog_modules = [
            "src.bot.cogs.price",
            "src.bot.cogs.track",
            "src.bot.cogs.trending",
            "src.bot.cogs.portfolio",
            "src.bot.cogs.forecast",
        ]
        for module in cog_modules:
            try:
                await self.load_extension(module)
                logger.info("bot.cog_loaded", module=module)
            except Exception as e:
                logger.error("bot.cog_load_failed", module=module, error=str(e))

        # Sync slash commands
        settings = get_settings()
        if settings.discord_guild_id:
            # Development: sync to a specific guild for instant propagation
            guild = discord.Object(id=int(settings.discord_guild_id))
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            logger.info("bot.commands_synced_guild", count=len(synced), guild_id=settings.discord_guild_id)
        else:
            # Production: global sync (up to 1 hour to propagate)
            synced = await self.tree.sync()
            logger.info("bot.commands_synced_global", count=len(synced))

    async def on_ready(self) -> None:
        """Called when the bot successfully connects to Discord."""
        global _bot_instance
        _bot_instance = self

        logger.info(
            "bot.ready",
            user=str(self.user),
            guilds=len(self.guilds),
        )
        print(f"✅ PokePulse bot ready as {self.user}")
        await self.change_presence(
            activity=discord.Activity(
                type=discord.ActivityType.watching,
                name="TCG prices | /price /track /trending",
            )
        )

    async def on_app_command_error(
        self,
        interaction: discord.Interaction,
        error: discord.app_commands.AppCommandError,
    ) -> None:
        """Global error handler for all slash commands.

        Catches unhandled errors from any cog and sends a user-friendly message.
        """
        logger.error(
            "bot.command_error",
            command=interaction.command.name if interaction.command else "unknown",
            user_id=str(interaction.user.id),
            error=str(error),
        )

        message = "⚠️ Something went wrong. Please try again in a moment."

        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


async def run_bot() -> None:
    """Start the Discord bot."""
    settings = get_settings()
    bot = PokePulseBot()

    try:
        await bot.start(settings.discord_bot_token)
    except discord.LoginFailure:
        logger.error("bot.login_failed", reason="Invalid token")
        sys.exit(1)
    finally:
        if not bot.is_closed():
            await bot.close()


async def run_api() -> None:
    """Start the FastAPI server using uvicorn programmatically."""
    config = uvicorn.Config(
        "src.api.main:app",
        host="0.0.0.0",
        port=8000,
        log_level="info",
        loop="none",  # Use the existing event loop (don't create a new one)
    )
    server = uvicorn.Server(config)
    await server.serve()


async def main() -> None:
    """Entry point: run bot, API server, and scheduler concurrently.

    asyncio.gather() starts all three coroutines in the same event loop.
    If any one raises an exception, the others are cancelled gracefully.

    This is the "single Railway process" design: one container runs
    the bot, API, and scheduler together, staying within free tier limits.
    """
    import structlog

    structlog.configure(
        processors=[
            structlog.stdlib.add_log_level,
            structlog.stdlib.add_logger_name,
            structlog.dev.ConsoleRenderer(),
        ]
    )

    settings = get_settings()
    logger.info("pokepulse.starting", environment=settings.environment)

    # Start the scheduler
    from src.jobs.scheduler import create_scheduler

    scheduler = create_scheduler()
    scheduler.start()
    logger.info("scheduler.started")

    try:
        # Run bot and API concurrently. Both are async servers that run
        # indefinitely until interrupted.
        await asyncio.gather(
            run_bot(),
            run_api(),
        )
    except KeyboardInterrupt:
        logger.info("pokepulse.shutting_down")
    finally:
        scheduler.shutdown(wait=False)
        logger.info("scheduler.stopped")


if __name__ == "__main__":
    asyncio.run(main())
