from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, rate_limit
from app.db.session import get_db
from app.models.user import User
from app.schemas.booking import BookingCreate, BookingOut, CancelBookingOut, PaginatedBookings
from app.services import booking_service

router = APIRouter(prefix="/bookings", tags=["Bookings"])


@router.post(
    "",
    response_model=BookingOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit)],
)
async def create_booking(
    body: BookingCreate,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=128),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await booking_service.create_booking(
        db,
        user=current_user,
        show_id=body.show_id,
        show_seat_ids=body.show_seat_ids,
        idem_key=idempotency_key,
    )


@router.get("", response_model=PaginatedBookings)
async def list_my_bookings(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    items, total = await booking_service.list_my_bookings(db, current_user.id, page=page, size=size)
    return PaginatedBookings(items=items, total=total, page=page, size=size)


@router.get("/{booking_id}", response_model=BookingOut)
async def get_booking(
    booking_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await booking_service.get_my_booking(db, current_user.id, booking_id)


@router.post("/{booking_id}/cancel", response_model=CancelBookingOut)
async def cancel_booking(
    booking_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await booking_service.cancel_booking(db, current_user.id, booking_id)
