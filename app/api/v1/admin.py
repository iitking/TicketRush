from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import require_admin
from app.db.session import get_db
from app.models.booking import Booking
from app.schemas.admin import RevenueReportOut
from app.schemas.catalog import (
    EventCreate,
    EventOut,
    HallCreate,
    HallOut,
    ShowCreate,
    ShowOut,
    VenueCreate,
    VenueOut,
)
from app.services import booking_service, catalog_service

router = APIRouter(prefix="/admin", tags=["Admin"], dependencies=[Depends(require_admin)])


@router.post("/venues", response_model=VenueOut, status_code=status.HTTP_201_CREATED)
async def create_venue(body: VenueCreate, db: AsyncSession = Depends(get_db)):
    return await catalog_service.create_venue(db, body)


@router.post("/halls", response_model=HallOut, status_code=status.HTTP_201_CREATED)
async def create_hall(body: HallCreate, db: AsyncSession = Depends(get_db)):
    return await catalog_service.create_hall(db, body)


@router.post("/events", response_model=EventOut, status_code=status.HTTP_201_CREATED)
async def create_event(body: EventCreate, db: AsyncSession = Depends(get_db)):
    return await catalog_service.create_event(db, body)


@router.post("/shows", response_model=ShowOut, status_code=status.HTTP_201_CREATED)
async def create_show(body: ShowCreate, db: AsyncSession = Depends(get_db)):
    return await catalog_service.create_show(db, body)


@router.patch("/shows/{show_id}/cancel", response_model=ShowOut)
async def cancel_show(show_id: UUID, db: AsyncSession = Depends(get_db)):
    return await booking_service.cancel_show_and_refund(db, show_id)


@router.get("/reports/revenue", response_model=RevenueReportOut)
async def revenue_report(
    from_date: date | None = Query(default=None, alias="from"),
    to_date: date | None = Query(default=None, alias="to"),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(
        func.count(Booking.id),
        func.coalesce(func.sum(Booking.total_amount), Decimal("0.00")),
    ).where(Booking.status == "CONFIRMED")

    if from_date:
        stmt = stmt.where(
            Booking.created_at >= datetime.combine(from_date, time.min, tzinfo=timezone.utc)
        )
    if to_date:
        stmt = stmt.where(
            Booking.created_at
            < datetime.combine(to_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
        )

    count, total = (await db.execute(stmt)).one()
    return RevenueReportOut(
        from_date=from_date,
        to_date=to_date,
        confirmed_bookings=int(count or 0),
        total_revenue=total or Decimal("0.00"),
    )
