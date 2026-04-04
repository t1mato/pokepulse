from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from typing import Any

import httpx
import structlog

from src.config import get_settings

logger = structlog.get_logger(__name__)


class ScraperError(Exception):
    """Raised when a scraper fails after all retries are exhausted."""


class RateLimitExceeded(ScraperError):
    """Raised when the remote API returns a 429 Too Many Requests."""


class BaseScraper(ABC):
    """Abstract base class for all data source scrapers.

    Provides:
      - A shared async httpx client with connection pooling
      - Automatic retry with exponential backoff
      - Per-request rate limiting via asyncio.sleep (non-blocking)
      - Structured logging with context (source, url, attempt)

    Subclasses implement `scrape_card()` to fetch prices for one card,
    and optionally `scrape_batch()` for bulk fetches.

    Usage::

        class MyApiScraper(BaseScraper):
            source_name = "myapi"
            requests_per_second = 2.0

            async def scrape_card(self, pokemon_tcg_id: str) -> list[dict[str, Any]]:
                ...

        async with MyApiScraper() as scraper:
            results = await scraper.scrape_card("sv3-125")
    """

    # Subclasses override these to configure their rate limit
    source_name: str = "unknown"
    requests_per_second: float = 1.0  # Conservative default

    def __init__(self) -> None:
        settings = get_settings()
        self._settings = settings
        self._client: httpx.AsyncClient | None = None
        # Track when the last request was made for rate limiting
        self._last_request_at: float = 0.0

    async def __aenter__(self) -> BaseScraper:
        """Open the HTTP client when entering an async context manager."""
        self._client = httpx.AsyncClient(
            timeout=self._settings.request_timeout_seconds,
            headers={
                "User-Agent": (
                    "PokePulse/0.1 (Pokemon TCG price tracker; "
                    "contact: github.com/pokepulse)"
                )
            },
            follow_redirects=True,
        )
        return self

    async def __aexit__(self, *args: Any) -> None:
        """Close the HTTP client when exiting the context manager."""
        if self._client:
            await self._client.aclose()
            self._client = None

    @property
    def client(self) -> httpx.AsyncClient:
        """Return the active HTTP client, raising if not in a context manager."""
        if self._client is None:
            raise RuntimeError(
                f"{self.__class__.__name__} must be used as an async context manager: "
                "`async with SomeScraper() as scraper: ...`"
            )
        return self._client

    async def _rate_limit(self) -> None:
        """Sleep if needed to respect the configured requests_per_second limit.

        This is the key async/sync difference: asyncio.sleep yields control
        back to the event loop, so the Discord bot and API server keep running
        while we wait. time.sleep() would freeze everything.
        """
        import time

        min_interval = 1.0 / self.requests_per_second
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < min_interval:
            await asyncio.sleep(min_interval - elapsed)
        self._last_request_at = time.monotonic()

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        """Make a GET request with automatic retry and rate limiting.

        Retries on network errors and 5xx responses with exponential backoff.
        Raises RateLimitExceeded on 429, ScraperError after all retries fail.

        Args:
            url: The URL to fetch.
            **kwargs: Additional arguments passed to httpx.AsyncClient.get().

        Returns:
            The successful HTTP response.

        Raises:
            RateLimitExceeded: If the server returns 429.
            ScraperError: If all retry attempts are exhausted.
        """
        max_retries = self._settings.max_retries
        backoff_factor = self._settings.retry_backoff_factor
        log = logger.bind(scraper=self.source_name, url=url)

        for attempt in range(1, max_retries + 1):
            await self._rate_limit()
            try:
                response = await self.client.get(url, **kwargs)

                if response.status_code == 429:
                    retry_after = int(response.headers.get("Retry-After", 60))
                    log.warning(
                        "scraper.rate_limited",
                        retry_after=retry_after,
                        attempt=attempt,
                    )
                    raise RateLimitExceeded(
                        f"{self.source_name} rate limit hit. Retry after {retry_after}s."
                    )

                if response.status_code >= 500:
                    wait = backoff_factor**attempt
                    log.warning(
                        "scraper.server_error",
                        status=response.status_code,
                        attempt=attempt,
                        retry_in=wait,
                    )
                    if attempt < max_retries:
                        await asyncio.sleep(wait)
                        continue
                    raise ScraperError(
                        f"{self.source_name} returned {response.status_code} "
                        f"after {max_retries} attempts."
                    )

                # Convert client errors (4xx) to ScraperError so callers
                # can catch ScraperError uniformly rather than httpx exceptions.
                if response.status_code >= 400:
                    raise ScraperError(
                        f"{self.source_name} HTTP {response.status_code} for {url}"
                    )
                return response

            except (httpx.ConnectError, httpx.TimeoutException, httpx.ReadError) as exc:
                wait = backoff_factor**attempt
                log.warning(
                    "scraper.network_error",
                    error=str(exc),
                    attempt=attempt,
                    retry_in=wait,
                )
                if attempt < max_retries:
                    await asyncio.sleep(wait)
                    continue
                raise ScraperError(
                    f"{self.source_name} network error after {max_retries} attempts: {exc}"
                ) from exc

        raise ScraperError(f"{self.source_name}: exhausted {max_retries} retry attempts.")

    @abstractmethod
    async def scrape_card(self, pokemon_tcg_id: str) -> list[dict[str, Any]]:
        """Fetch current price data for a single card.

        Args:
            pokemon_tcg_id: The pokemontcg.io card ID (e.g. "sv3-125").

        Returns:
            A list of price data dicts, each ready to be inserted as a
            PriceSnapshot. Each dict should include at minimum:
            {source, condition, price_market, price_low, price_mid, price_high}
        """
        ...
