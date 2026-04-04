from __future__ import annotations

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from src.api.routes import cards, forecast, prices, trending

logger = structlog.get_logger(__name__)


def create_app() -> FastAPI:
    """Create and configure the FastAPI application.

    The app is created via factory function (not module-level instantiation)
    so tests can create fresh instances without global state leaking.

    Routes:
        GET /cards           — list cards with pagination
        GET /cards/search    — fuzzy name search
        GET /cards/{id}      — card detail
        GET /prices/{id}/current   — latest price + 24h change
        GET /prices/{id}/history   — daily OHLCV history for charting
        GET /trending        — top price movers
        GET /forecast/{id}   — pre-computed ML predictions

    Docs available at /docs (Swagger UI) and /redoc.
    """
    app = FastAPI(
        title="PokePulse API",
        description=(
            "Pokemon TCG market intelligence API. "
            "Tracks card prices from TCGPlayer, powers the Discord bot, "
            "and provides data for the web dashboard."
        ),
        version="0.1.0",
        docs_url="/docs",
        redoc_url="/redoc",
    )

    # CORS — allow the Next.js frontend and any localhost dev server
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",  # Next.js dev server
            "https://*.vercel.app",   # Vercel deployments
        ],
        allow_credentials=True,
        allow_methods=["GET"],  # Read-only API for now
        allow_headers=["*"],
    )

    # Register route modules
    app.include_router(cards.router)
    app.include_router(prices.router)
    app.include_router(trending.router)
    app.include_router(forecast.router)

    @app.get("/health")
    async def health() -> dict[str, str]:
        """Health check endpoint for Railway and uptime monitors."""
        return {"status": "ok"}

    logger.info("api.created", routes=len(app.routes))
    return app


# Module-level app instance for uvicorn: `uvicorn src.api.main:app`
app = create_app()
