from __future__ import annotations

import uuid

from sqlalchemy import Date, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from src.database import Base


class CardSet(Base):
    """A Pokemon TCG set (e.g. 'Obsidian Flames', 'Paldea Evolved').

    One set contains many cards. Sets are synced from pokemontcg.io and
    used to group cards and track release-date effects on pricing.
    """

    __tablename__ = "card_sets"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    series: Mapped[str | None] = mapped_column(String(255))
    release_date: Mapped[str | None] = mapped_column(Date)
    total_cards: Mapped[int | None] = mapped_column(Integer)
    set_code: Mapped[str | None] = mapped_column(String(20), unique=True)  # e.g. "sv3"
    logo_url: Mapped[str | None] = mapped_column(Text)
    pokemon_tcg_id: Mapped[str | None] = mapped_column(String(100), unique=True)  # pokemontcg.io set id
    created_at: Mapped[str] = mapped_column(server_default=func.now())

    # Relationships
    cards: Mapped[list[Card]] = relationship("Card", back_populates="card_set", lazy="noload")

    def __repr__(self) -> str:
        return f"<CardSet {self.name!r} ({self.set_code})>"


class Card(Base):
    """A unique Pokemon TCG card (e.g. 'Charizard ex' from Obsidian Flames).

    Each physical card printing is a separate row. The `pokemon_tcg_id` is the
    authoritative identifier from pokemontcg.io (e.g. 'sv3-125'). The
    `tcgplayer_id` links to the TCGPlayer product page for price history.
    """

    __tablename__ = "cards"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    set_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), ForeignKey("card_sets.id"))
    card_number: Mapped[str | None] = mapped_column(String(20))  # e.g. "125/197"
    rarity: Mapped[str | None] = mapped_column(String(50))  # "Double Rare", "Illustration Rare"
    card_type: Mapped[str | None] = mapped_column(String(50))  # "Pokemon", "Trainer", "Energy"
    hp: Mapped[int | None] = mapped_column(Integer)
    image_url: Mapped[str | None] = mapped_column(Text)
    tcgplayer_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    pokemon_tcg_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    created_at: Mapped[str] = mapped_column(server_default=func.now())
    updated_at: Mapped[str] = mapped_column(server_default=func.now(), onupdate=func.now())

    # Relationships
    card_set: Mapped[CardSet | None] = relationship("CardSet", back_populates="cards", lazy="noload")
    price_snapshots: Mapped[list] = relationship("PriceSnapshot", back_populates="card", lazy="noload")
    price_forecasts: Mapped[list] = relationship("PriceForecast", back_populates="card", lazy="noload")
    user_alerts: Mapped[list] = relationship("UserAlert", back_populates="card", lazy="noload")
    portfolio_entries: Mapped[list] = relationship("PortfolioEntry", back_populates="card", lazy="noload")

    # Indexes — defined at class level so Alembic can detect them
    __table_args__ = (
        Index("ix_cards_name", "name"),
        Index("ix_cards_set_id", "set_id"),
        Index("ix_cards_rarity", "rarity"),
        # pg_trgm GIN index for fuzzy search — created manually in migration
        # because SQLAlchemy doesn't natively express GIN+trgm
    )

    def __repr__(self) -> str:
        return f"<Card {self.name!r} #{self.card_number}>"
