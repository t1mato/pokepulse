from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.dependencies import get_db
from src.models.card import Card, CardSet
from src.services.search_service import CardNotFoundError, search_cards

router = APIRouter(prefix="/cards", tags=["cards"])


class CardSetResponse(BaseModel):
    """API response schema for a card set."""

    id: uuid.UUID
    name: str
    series: str | None
    release_date: str | None
    set_code: str | None
    logo_url: str | None
    pokemon_tcg_id: str | None

    model_config = {"from_attributes": True}


class CardResponse(BaseModel):
    """API response schema for a card."""

    id: uuid.UUID
    name: str
    card_number: str | None
    rarity: str | None
    card_type: str | None
    hp: int | None
    image_url: str | None
    tcgplayer_id: str | None
    pokemon_tcg_id: str | None
    set_id: uuid.UUID | None

    model_config = {"from_attributes": True}


@router.get("/search", response_model=list[CardResponse])
async def search(
    q: str = Query(..., min_length=2, description="Card name search query"),
    limit: int = Query(5, ge=1, le=25),
    db: AsyncSession = Depends(get_db),
) -> list[CardResponse]:
    """Fuzzy-search cards by name using pg_trgm similarity.

    Returns up to `limit` cards sorted by similarity score.
    """
    try:
        results = await search_cards(db, q, limit=limit)
        return [CardResponse.model_validate(r.card) for r in results]
    except CardNotFoundError:
        return []


@router.get("/{card_id}", response_model=CardResponse)
async def get_card(
    card_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> CardResponse:
    """Fetch a single card by its internal UUID."""
    stmt = select(Card).where(Card.id == card_id)
    result = await db.execute(stmt)
    card = result.scalar_one_or_none()
    if not card:
        raise HTTPException(status_code=404, detail="Card not found.")
    return CardResponse.model_validate(card)


@router.get("", response_model=list[CardResponse])
async def list_cards(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    set_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
) -> list[CardResponse]:
    """List cards with optional set filter and pagination."""
    stmt = select(Card).offset((page - 1) * page_size).limit(page_size).order_by(Card.name)
    if set_id:
        stmt = stmt.where(Card.set_id == set_id)
    result = await db.execute(stmt)
    cards = result.scalars().all()
    return [CardResponse.model_validate(c) for c in cards]
