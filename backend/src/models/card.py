from __future__ import annotations

import uuid

# SQLAlchemy column types - each one maps to a PostgreSQL column type
# Date -> DATE, ForeignKey -> references another table, Index -> speeds up queries
# Integer -> INTEGER, String -> VARCHAR, Text -> TEXT
from sqlalchemy import Date, ForeignKey, Index, Integer, String, Text

# PostgreSQL-specific UUID column type. this uses Postgres's native UUID type
# rather than storing it as a plain string
from sqlalchemy.dialects.postgresql import UUID

# Mapped and mapped_column are SQLAlchemy's modern way of defining columns
# combine Python type hints with database column definitions
# relationship defines connections between tables (e.g. a set has many cards)
from sqlalchemy.orm import Mapped, mapped_column, relationship

# func.now() generates SQL function NOW(), returns current timestamp from db server
from sqlalchemy.sql import func

# base class from database.py that all models inherit from
from src.database import Base


class CardSet(Base):
    """A Pokemon TCG set (e.g. 'Obsidian Flames', 'Paldea Evolved').

    One set contains many cards. Sets are synced from pokemontcg.io and
    used to group cards and track release-date effects on pricing.
    """

    # actual table name is PostgreSQL
    __tablename__ = "card_sets"

    # SYNTAX WRITTEN AS:
    # - left side: tells Python what attribute and what type of data is held, works with SQLAlchemy
    # - right side: database column, tells PostgreSQL how to create and constrain this column

    # primary key - UUID
    # as_uuid=True means SQLAlchemy treats it as a Python uuid object, not string
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    # set's display name. nullable=False means this column is required, every set must have a name
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    # broader series this set belongs to. field is optional, can be null
    series: Mapped[str | None] = mapped_column(String(255))

    # when the set was officially released. field is optional, can be null
    release_date: Mapped[str | None] = mapped_column(Date)

    # num of cards in this set. field is optional, can be null
    total_cards: Mapped[int | None] = mapped_column(Integer)

    # unique=True means no two sets can share the same code
    set_code: Mapped[str | None] = mapped_column(String(20), unique=True)  # e.g. "sv3"
    logo_url: Mapped[str | None] = mapped_column(Text)

    # ID used by pokemontcg API to identify this set. unique so we can look up sets by API ID without dupes
    pokemon_tcg_id: Mapped[str | None] = mapped_column(String(100), unique=True)  # pokemontcg.io set id

    # server_default means database itself generates the value, not Python code
    created_at: Mapped[str] = mapped_column(server_default=func.now())

    # Relationships

    # one set has many cards.
    # back_populates="card_set" means the Card model has a matching relationship pointing back here
    # lazy="noload" means cards are NOT automatically fetched when you load a set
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
    # Added when migrating from pokemontcg.io to PokeWallet as primary price source.
    # NULL until a sync run populates it. The price scrape job queries by this column.
    pokewallet_id: Mapped[str | None] = mapped_column(String(100), unique=True, nullable=True)
    created_at: Mapped[str] = mapped_column(server_default=func.now())
    updated_at: Mapped[str] = mapped_column(server_default=func.now(), onupdate=func.now())

    # Relationships
    card_set: Mapped[CardSet | None] = relationship("CardSet", back_populates="cards", lazy="noload")
    price_snapshots: Mapped[list] = relationship("PriceSnapshot", back_populates="card", lazy="noload")
    price_forecasts: Mapped[list] = relationship("PriceForecast", back_populates="card", lazy="noload")
    user_alerts: Mapped[list] = relationship("UserAlert", back_populates="card", lazy="noload")
    portfolio_entries: Mapped[list] = relationship("PortfolioEntry", back_populates="card", lazy="noload")

    # Indexes — defined at class level so Alembic can detect them

    # these make queries faster for specific columns
    # without indexes, searching by name would scan every single row
    # with index, database can jump directly to matching rows
    __table_args__ = (
        Index("ix_cards_name", "name"), # speed up searches by card name
        Index("ix_cards_set_id", "set_id"), # speed up "all cards in set X" queries
        Index("ix_cards_rarity", "rarity"), # speed up filtering by rarity
        # pg_trgm GIN index for fuzzy search — created manually in migration
        # because SQLAlchemy doesn't natively express GIN+trgm
    )

    def __repr__(self) -> str:
        return f"<Card {self.name!r} #{self.card_number}>"
