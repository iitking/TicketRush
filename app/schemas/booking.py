from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class BookingCreate(BaseModel):
    show_id: UUID
    show_seat_ids: list[UUID] = Field(min_length=1)


class BookingSeatOut(BaseModel):
    id: UUID
    row_label: str | None = None
    seat_number: int | None = None
    seat_type: str | None = None
    price: Decimal


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    user_id: UUID
    show_id: UUID
    status: str
    total_amount: Decimal
    idempotency_key: str
    ticket_code: str | None
    qr_code_base64: str | None = None
    expires_at: datetime
    created_at: datetime
    cancelled_at: datetime | None
    seats: list[BookingSeatOut] = []


class PaginatedBookings(BaseModel):
    items: list[BookingOut]
    total: int
    page: int
    size: int


class CancelBookingOut(BaseModel):
    booking_id: UUID
    status: str
    refund_percentage: int
    refund_amount: Decimal
    cancelled_at: datetime
