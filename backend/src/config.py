from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables.

    All values can be overridden by setting the corresponding environment variable.
    For local development, copy .env.example to .env and fill in values.
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Database
    database_url: str # env variables with no default values are required

    # Supabase (optional in development)
    supabase_url: str = ""
    supabase_anon_key: str = ""

    # Discord
    discord_bot_token: str
    discord_application_id: str
    discord_guild_id: str = ""

    # Pokemon TCG API (archived — kept for reference; no longer primary source)
    pokemon_tcg_api_key: str = ""

    # PokeWallet API (primary price source — free tier: 100 req/hr, 1,000 req/day)
    pokewallet_api_key: str = ""

    # App settings
    environment: str = "development" # env variables with default values are not required
    log_level: str = "INFO"

    # Scheduler intervals.
    # price_scrape_interval_minutes is 180 (3h) to stay under PokeWallet's 1,000 req/day cap.
    # 8 windows/day × 100 cards/window (price_scrape_card_limit) = 800 req/day.
    price_scrape_interval_minutes: int = 180
    card_sync_interval_hours: int = 24
    forecast_interval_hours: int = 6

    # Price scrape card limit: how many cards to fetch per scrape window.
    # 100 cards × 8 windows/day (180-min interval) = 800 req/day (under 1,000/day cap).
    price_scrape_card_limit: int = 100

    # Scraper settings
    request_timeout_seconds: float = 30.0
    max_retries: int = 3
    retry_backoff_factor: float = 2.0

    # Alert settings
    max_alerts_per_user: int = 25
    alert_dm_cooldown_seconds: int = 300  # 5 minutes


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
