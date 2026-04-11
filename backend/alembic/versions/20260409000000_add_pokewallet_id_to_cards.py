"""add pokewallet_id to cards

Revision ID: 20260409000000
Revises: 20260404134733
Create Date: 2026-04-09 00:00:00.000000

Adds a nullable pokewallet_id column to the cards table. This is the card
identifier used by the PokeWallet API (our new primary price source after
pokemontcg.io moved to a paid model). Null until a sync run populates it.

The price scrape job queries cards WHERE pokewallet_id IS NOT NULL so it
only fetches prices for cards that have been mapped to a PokeWallet ID.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "20260409000000"
down_revision = "20260404134733"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "cards",
        sa.Column("pokewallet_id", sa.String(100), nullable=True, unique=True),
    )
    op.create_index("ix_cards_pokewallet_id", "cards", ["pokewallet_id"])


def downgrade() -> None:
    op.drop_index("ix_cards_pokewallet_id", table_name="cards")
    op.drop_column("cards", "pokewallet_id")
