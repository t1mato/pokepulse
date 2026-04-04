from __future__ import annotations

from src.config import Settings


def test_settings_load_from_env() -> None:
    settings = Settings()
    assert settings.database_url == "postgresql+asyncpg://postgres:password@localhost:5432/pokepulse_test"
    assert settings.discord_bot_token == "test-token"
    assert settings.price_scrape_interval_minutes == 30  # default value


def test_settings_has_sensible_defaults() -> None:
    settings = Settings()
    assert settings.environment == "development"
    assert settings.log_level == "INFO"
