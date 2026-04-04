"""initial schema

Revision ID: 20260404134733
Revises:
Create Date: 2026-04-04 13:47:33.000000

Creates all core tables for PokePulse:
  - card_sets, cards         — card catalog (synced from pokemontcg.io)
  - price_snapshots          — raw per-scrape price data
  - price_daily              — daily OHLCV aggregates for charting
  - price_forecasts          — ML model predictions (Prophet + ARIMA)
  - user_alerts              — Discord price alert subscriptions
  - portfolio_entries        — user card holdings

Also installs pg_trgm extension and creates a GIN index on cards.name
for fast fuzzy-search via pg_trgm similarity() function.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260404134733"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Enable pg_trgm for fuzzy card name search.
    # This is safe to run multiple times (IF NOT EXISTS).
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    # ------------------------------------------------------------------ #
    # card_sets                                                            #
    # ------------------------------------------------------------------ #
    op.create_table(
        "card_sets",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("series", sa.String(255), nullable=True),
        sa.Column("release_date", sa.Date(), nullable=True),
        sa.Column("total_cards", sa.Integer(), nullable=True),
        sa.Column("set_code", sa.String(20), nullable=True, unique=True),
        sa.Column("logo_url", sa.Text(), nullable=True),
        sa.Column("pokemon_tcg_id", sa.String(100), nullable=True, unique=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    # ------------------------------------------------------------------ #
    # cards                                                                #
    # ------------------------------------------------------------------ #
    op.create_table(
        "cards",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column(
            "set_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("card_sets.id"),
            nullable=True,
        ),
        sa.Column("card_number", sa.String(20), nullable=True),
        sa.Column("rarity", sa.String(50), nullable=True),
        sa.Column("card_type", sa.String(50), nullable=True),
        sa.Column("hp", sa.Integer(), nullable=True),
        sa.Column("image_url", sa.Text(), nullable=True),
        sa.Column("tcgplayer_id", sa.String(100), nullable=True, unique=True),
        sa.Column("pokemon_tcg_id", sa.String(100), nullable=True, unique=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_cards_name", "cards", ["name"])
    op.create_index("ix_cards_set_id", "cards", ["set_id"])
    op.create_index("ix_cards_rarity", "cards", ["rarity"])
    # GIN index for pg_trgm fuzzy search — enables fast similarity() queries.
    # This can't be expressed with standard SQLAlchemy Index syntax,
    # so we use raw SQL here (and in the corresponding downgrade).
    op.execute(
        "CREATE INDEX ix_cards_name_trgm ON cards USING GIN (name gin_trgm_ops)"
    )

    # ------------------------------------------------------------------ #
    # price_snapshots                                                      #
    # ------------------------------------------------------------------ #
    op.create_table(
        "price_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "card_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cards.id"),
            nullable=False,
        ),
        sa.Column("source", sa.String(50), nullable=False),
        sa.Column("condition", sa.String(30), nullable=False, server_default="near_mint"),
        sa.Column("price_market", sa.Numeric(10, 2), nullable=True),
        sa.Column("price_low", sa.Numeric(10, 2), nullable=True),
        sa.Column("price_mid", sa.Numeric(10, 2), nullable=True),
        sa.Column("price_high", sa.Numeric(10, 2), nullable=True),
        sa.Column("currency", sa.String(3), nullable=False, server_default="USD"),
        sa.Column(
            "scraped_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_price_snapshots_card_source_time",
        "price_snapshots",
        ["card_id", "source", "scraped_at"],
    )
    op.create_index("ix_price_snapshots_scraped_at", "price_snapshots", ["scraped_at"])

    # ------------------------------------------------------------------ #
    # price_daily                                                          #
    # ------------------------------------------------------------------ #
    op.create_table(
        "price_daily",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "card_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cards.id"),
            nullable=False,
        ),
        sa.Column("source", sa.String(50), nullable=False),
        sa.Column("condition", sa.String(30), nullable=False, server_default="near_mint"),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("price_open", sa.Numeric(10, 2), nullable=True),
        sa.Column("price_close", sa.Numeric(10, 2), nullable=True),
        sa.Column("price_high", sa.Numeric(10, 2), nullable=True),
        sa.Column("price_low", sa.Numeric(10, 2), nullable=True),
        sa.Column("price_avg", sa.Numeric(10, 2), nullable=True),
        sa.Column("volume", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_unique_constraint(
        "uq_price_daily", "price_daily", ["card_id", "source", "condition", "date"]
    )

    # ------------------------------------------------------------------ #
    # price_forecasts                                                      #
    # ------------------------------------------------------------------ #
    op.create_table(
        "price_forecasts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "card_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cards.id"),
            nullable=False,
        ),
        sa.Column("model_type", sa.String(30), nullable=False),
        sa.Column("forecast_date", sa.Date(), nullable=False),
        sa.Column("predicted_price", sa.Numeric(10, 2), nullable=False),
        sa.Column("lower_bound", sa.Numeric(10, 2), nullable=True),
        sa.Column("upper_bound", sa.Numeric(10, 2), nullable=True),
        sa.Column("confidence", sa.Numeric(5, 4), nullable=True),
        sa.Column(
            "generated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_price_forecasts_card_date", "price_forecasts", ["card_id", "forecast_date"]
    )

    # ------------------------------------------------------------------ #
    # user_alerts                                                          #
    # ------------------------------------------------------------------ #
    op.create_table(
        "user_alerts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("discord_user_id", sa.String(50), nullable=False),
        sa.Column(
            "card_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cards.id"),
            nullable=False,
        ),
        sa.Column("alert_type", sa.String(30), nullable=False),
        sa.Column("threshold", sa.Numeric(10, 2), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("last_triggered", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_user_alerts_discord_user_id", "user_alerts", ["discord_user_id"])
    op.create_index("ix_user_alerts_card_id", "user_alerts", ["card_id"])
    op.create_index("ix_user_alerts_is_active", "user_alerts", ["is_active"])

    # ------------------------------------------------------------------ #
    # portfolio_entries                                                    #
    # ------------------------------------------------------------------ #
    op.create_table(
        "portfolio_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("discord_user_id", sa.String(50), nullable=False),
        sa.Column(
            "card_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cards.id"),
            nullable=False,
        ),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("purchase_price", sa.Numeric(10, 2), nullable=True),
        sa.Column("purchase_date", sa.Date(), nullable=True),
        sa.Column("condition", sa.String(30), nullable=False, server_default="near_mint"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.TIMESTAMP(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_portfolio_entries_discord_user_id", "portfolio_entries", ["discord_user_id"]
    )


def downgrade() -> None:
    op.drop_table("portfolio_entries")
    op.drop_table("user_alerts")
    op.drop_table("price_forecasts")
    op.drop_table("price_daily")
    op.drop_table("price_snapshots")
    op.execute("DROP INDEX IF EXISTS ix_cards_name_trgm")
    op.drop_table("cards")
    op.drop_table("card_sets")
