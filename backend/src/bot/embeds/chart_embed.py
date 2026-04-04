from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

import discord

# Matplotlib is imported lazily (inside functions) to avoid slowing bot startup.
# The first chart render will be slightly slower due to the import.


def generate_price_chart(
    card_name: str,
    history_dates: list[date],
    history_prices: list[Decimal | None],
    forecast_dates: list[date] | None = None,
    forecast_prices: list[Decimal] | None = None,
    forecast_lower: list[Decimal] | None = None,
    forecast_upper: list[Decimal] | None = None,
) -> discord.File:
    """Generate a price history + optional forecast chart as a Discord file.

    Chart layout:
      - Historical prices: solid teal line
      - Today: vertical dashed gray line
      - Forecast: dashed orange line with shaded 95% CI
      - Dark background to match Discord's dark theme

    The chart is rendered to a BytesIO buffer (no temp files on disk)
    and returned as a discord.File ready to attach to a message.

    Args:
        card_name: Used in the chart title.
        history_dates: List of dates for the historical price line.
        history_prices: Corresponding prices (None values are skipped).
        forecast_dates: Future dates for the forecast line.
        forecast_prices: Predicted prices.
        forecast_lower: Lower confidence bound.
        forecast_upper: Upper confidence bound.

    Returns:
        discord.File with filename "price_chart.png".
    """
    import matplotlib
    matplotlib.use("Agg")  # Non-interactive backend (no GUI)
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates
    from matplotlib.patches import Patch

    # Filter out None prices
    valid_history = [
        (d, p) for d, p in zip(history_dates, history_prices) if p is not None
    ]

    fig, ax = plt.subplots(figsize=(10, 5))

    # Dark Discord-like background
    fig.patch.set_facecolor("#2f3136")
    ax.set_facecolor("#2f3136")
    ax.tick_params(colors="#dcddde", labelsize=9)
    ax.spines[:].set_color("#72767d")

    if valid_history:
        h_dates = [d for d, _ in valid_history]
        h_prices = [float(p) for _, p in valid_history]
        ax.plot(h_dates, h_prices, color="#5865f2", linewidth=2, label="Historical")
        ax.fill_between(h_dates, h_prices, alpha=0.1, color="#5865f2")

    # Today line
    today = date.today()
    ax.axvline(
        x=today,
        color="#72767d",
        linestyle="--",
        linewidth=1,
        label="Today",
    )

    # Forecast line + confidence interval
    if forecast_dates and forecast_prices:
        f_dates = list(forecast_dates)
        f_prices = [float(p) for p in forecast_prices]
        ax.plot(f_dates, f_prices, color="#faa61a", linestyle="--", linewidth=2, label="Forecast")

        if forecast_lower and forecast_upper:
            ax.fill_between(
                f_dates,
                [float(p) for p in forecast_lower],
                [float(p) for p in forecast_upper],
                alpha=0.2,
                color="#faa61a",
                label="95% CI",
            )

    # Labels and formatting
    ax.set_title(f"{card_name} — Price History", color="#ffffff", fontsize=12, pad=12)
    ax.set_xlabel("Date", color="#dcddde", fontsize=9)
    ax.set_ylabel("Price (USD)", color="#dcddde", fontsize=9)
    ax.yaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"${x:.2f}"))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%b %d"))
    ax.xaxis.set_major_locator(mdates.WeekdayLocator(interval=2))
    plt.xticks(rotation=30)

    legend = ax.legend(
        facecolor="#40444b",
        edgecolor="#72767d",
        labelcolor="#dcddde",
        fontsize=8,
    )

    plt.tight_layout()

    # Render to BytesIO — no disk I/O needed
    buf = io.BytesIO()
    plt.savefig(buf, format="png", dpi=120, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)
    buf.seek(0)

    return discord.File(buf, filename="price_chart.png")
