from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.schemas.catalog import EventOut, PaginatedEvents, ShowOut
from app.services import catalog_service

router = APIRouter(prefix="/events", tags=["Catalog"])


@router.get("", response_model=PaginatedEvents)
async def list_events(
    city: str | None = Query(default=None),
    category: str | None = Query(default=None),
    q: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    items, total = await catalog_service.list_events(
        db, city=city, category=category, q=q, page=page, size=size
    )
    return PaginatedEvents(items=items, total=total, page=page, size=size)


@router.get("/{event_id}", response_model=EventOut)
async def get_event(event_id: UUID, db: AsyncSession = Depends(get_db)):
    return await catalog_service.get_event(db, event_id)


@router.get("/{event_id}/shows", response_model=list[ShowOut])
async def list_event_shows(
    event_id: UUID,
    date_filter: date | None = Query(default=None, alias="date"),
    city: str | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    return await catalog_service.list_event_shows(db, event_id, show_date=date_filter, city=city)
