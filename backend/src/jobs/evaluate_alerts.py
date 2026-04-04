from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timezone

import structlog

from src.database import get_db
from src.services.alert_service import (
    AlertTrigger,
    evaluate_alert,
    get_all_active_alerts,
    mark_alert_triggered,
)
from src.services.price_service import get_latest_price

logger = structlog.get_logger(__name__)

# DM rate limiting: max 1 DM per user per N seconds (from settings)
# Tracks when each user last received a DM in this run
_last_dm_sent: dict[str, datetime] = {}


async def run_alert_evaluation() -> None:
    """Evaluate all active price alerts and dispatch DMs to triggered users.

    Runs every 30 minutes (after each price scrape). For each active alert:
      1. Fetch the latest price for the card
      2. Check if the alert threshold is crossed
      3. If triggered, queue a DM to the user

    DM dispatch is rate-limited: a user receives at most 1 DM per 5 minutes
    even if multiple alerts trigger simultaneously. Queued alerts are batched
    into a single message (up to 10 embeds per Discord message).

    The Discord bot must be available (imported in bot/main.py) for DMs to work.
    When running tests or without a bot token, DMs are logged but not sent.
    """
    log = logger.bind(job="alert_evaluation")
    log.info("alert_evaluation.started")

    triggers_by_user: dict[str, list[AlertTrigger]] = defaultdict(list)
    evaluated = 0
    triggered = 0

    try:
        async with get_db() as db:
            alerts = await get_all_active_alerts(db)
            log.info("alert_evaluation.alerts_loaded", count=len(alerts))

            for alert in alerts:
                evaluated += 1
                try:
                    current_price = await get_latest_price(
                        db,
                        card_id=alert.card_id,
                        condition="near_mint",
                    )
                    if not current_price:
                        continue

                    trigger = evaluate_alert(alert, current_price)
                    if trigger:
                        triggers_by_user[alert.discord_user_id].append(trigger)
                        triggered += 1
                        await mark_alert_triggered(db, alert)

                except Exception as e:
                    log.warning(
                        "alert_evaluation.alert_check_failed",
                        alert_id=str(alert.id),
                        error=str(e),
                    )

    except Exception as e:
        log.error("alert_evaluation.failed", error=str(e))
        raise

    # Dispatch DMs outside the DB session (Discord API calls don't need it)
    if triggers_by_user:
        await _dispatch_dms(triggers_by_user)

    log.info(
        "alert_evaluation.complete",
        evaluated=evaluated,
        triggered=triggered,
        users_to_dm=len(triggers_by_user),
    )


async def _dispatch_dms(triggers_by_user: dict[str, list[AlertTrigger]]) -> None:
    """Send DMs to users whose alerts triggered.

    Rate-limited to 1 DM per user per 5 minutes. Batches multiple
    triggers into a single message (up to 10 embeds per Discord message).

    Args:
        triggers_by_user: Map of discord_user_id → list of AlertTrigger.
    """
    from src.config import get_settings

    settings = get_settings()
    cooldown = settings.alert_dm_cooldown_seconds

    for user_id, triggers in triggers_by_user.items():
        now = datetime.now(tz=timezone.utc)

        # Rate limit check
        last_dm = _last_dm_sent.get(user_id)
        if last_dm and (now - last_dm).total_seconds() < cooldown:
            logger.info(
                "alert_evaluation.dm_rate_limited",
                user_id=user_id,
                queued_count=len(triggers),
            )
            continue

        try:
            await _send_alert_dm(user_id, triggers)
            _last_dm_sent[user_id] = now
        except Exception as e:
            logger.error(
                "alert_evaluation.dm_failed",
                user_id=user_id,
                error=str(e),
            )


async def _send_alert_dm(user_id: str, triggers: list[AlertTrigger]) -> None:
    """Send a DM to a Discord user about their triggered alerts.

    Imports the Discord bot client lazily so this module can be used
    in testing/scripts without requiring a bot token.

    Args:
        user_id: Discord user snowflake ID as string.
        triggers: List of AlertTrigger objects to report.
    """
    try:
        from src.bot.main import get_bot_client  # type: ignore[import]
    except ImportError:
        logger.warning("alert_evaluation.bot_not_available", user_id=user_id)
        return

    bot = get_bot_client()
    if bot is None:
        return

    try:
        discord_user = await bot.fetch_user(int(user_id))
    except Exception as e:
        logger.warning("alert_evaluation.user_fetch_failed", user_id=user_id, error=str(e))
        return

    # Build embeds for each trigger (max 10 per Discord message)
    from src.bot.embeds.price_embed import build_alert_embed

    # Send in batches of 10
    for i in range(0, len(triggers), 10):
        batch = triggers[i : i + 10]
        embeds = [build_alert_embed(t) for t in batch]
        try:
            await discord_user.send(embeds=embeds)
            logger.info(
                "alert_evaluation.dm_sent",
                user_id=user_id,
                embeds_sent=len(embeds),
            )
        except Exception as e:
            logger.error(
                "alert_evaluation.dm_send_failed",
                user_id=user_id,
                error=str(e),
            )
        # Small delay between batches to avoid Discord rate limits
        if i + 10 < len(triggers):
            await asyncio.sleep(1)
