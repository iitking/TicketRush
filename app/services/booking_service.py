from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.exceptions import BadRequestError, ConflictError, ForbiddenError, NotFoundError
from app.core.redis import invalidate_seat_cache
from app.models.booking import Booking
from app.models.payment import Payment
from app.models.show import Show
from app.models.show_seat import ShowSeat
from app.models.user import User
from app.schemas.booking import BookingOut, BookingSeatOut, CancelBookingOut
from app.services.ticket_service import calculate_refund, generate_qr_base64


def _to_booking_out(booking: Booking) -> BookingOut:
    seats_out: list[BookingSeatOut] = []
    for ss in booking.show_seats:
        seat = ss.seat
        seats_out.append(
            BookingSeatOut(
                id=ss.id,
                row_label=seat.row_label if seat else None,
                seat_number=seat.seat_number if seat else None,
                seat_type=seat.seat_type if seat else None,
                price=ss.price,
            )
        )

    qr = generate_qr_base64(booking.ticket_code) if booking.ticket_code else None
    return BookingOut(
        id=booking.id,
        user_id=booking.user_id,
        show_id=booking.show_id,
        status=booking.status,
        total_amount=booking.total_amount,
        idempotency_key=booking.idempotency_key,
        ticket_code=booking.ticket_code,
        qr_code_base64=qr,
        expires_at=booking.expires_at,
        created_at=booking.created_at,
        cancelled_at=booking.cancelled_at,
        seats=seats_out,
    )


async def _load_booking_with_seats(db: AsyncSession, booking_id: UUID) -> Booking:
    booking = await db.scalar(
        select(Booking)
        .options(selectinload(Booking.show_seats).selectinload(ShowSeat.seat))
        .where(Booking.id == booking_id)
    )
    if not booking:
        raise NotFoundError("BOOKING_NOT_FOUND", "Booking not found.")
    return booking


async def create_booking(
    db: AsyncSession,
    *,
    user: User,
    show_id: UUID,
    show_seat_ids: list[UUID],
    idem_key: str,
) -> BookingOut:
    ids = sorted(set(show_seat_ids))
    if not ids or len(ids) > settings.MAX_SEATS_PER_BOOKING:
        raise BadRequestError(
            "INVALID_SEAT_COUNT",
            f"You must select between 1 and {settings.MAX_SEATS_PER_BOOKING} seats.",
        )

    now = datetime.now(timezone.utc)
    until = now + timedelta(minutes=settings.SEAT_HOLD_MINUTES)
    booking_id: UUID | None = None

    try:
        async with db.begin():
            existing = await db.scalar(
                select(Booking).where(
                    Booking.user_id == user.id, Booking.idempotency_key == idem_key
                )
            )
            if existing:
                booking_id = existing.id
            else:
                show = await db.get(Show, show_id)
                if not show or show.status != "SCHEDULED" or show.start_time <= now:
                    raise BadRequestError("SHOW_NOT_BOOKABLE", "Show is not open for booking.")

                seats = (
                    (
                        await db.execute(
                            select(ShowSeat)
                            .where(ShowSeat.show_id == show_id, ShowSeat.id.in_(ids))
                            .order_by(ShowSeat.id)
                            .with_for_update()
                        )
                    )
                    .scalars()
                    .all()
                )

                if len(seats) != len(ids):
                    raise BadRequestError(
                        "INVALID_SEATS",
                        "One or more seats do not belong to the specified show.",
                    )

                taken = [
                    str(s.id)
                    for s in seats
                    if not (
                        s.status == "AVAILABLE"
                        or (
                            s.status == "LOCKED"
                            and s.locked_until is not None
                            and s.locked_until < now
                        )
                    )
                ]
                if taken:
                    raise ConflictError(
                        "SEATS_UNAVAILABLE",
                        "One or more selected seats are no longer available.",
                        details={"show_seat_ids": taken},
                    )

                total_amount = sum((s.price for s in seats), Decimal("0.00"))
                booking = Booking(
                    user_id=user.id,
                    show_id=show_id,
                    status="PENDING",
                    total_amount=total_amount,
                    idempotency_key=idem_key,
                    expires_at=until,
                )
                db.add(booking)
                await db.flush()

                for s in seats:
                    s.status = "LOCKED"
                    s.locked_by = user.id
                    s.locked_until = until
                    s.booking_id = booking.id
                    s.version += 1

                booking_id = booking.id
    except IntegrityError:
        await db.rollback()
        existing = await db.scalar(
            select(Booking).where(Booking.user_id == user.id, Booking.idempotency_key == idem_key)
        )
        if not existing:
            raise
        booking_id = existing.id

    await invalidate_seat_cache(show_id)
    loaded = await _load_booking_with_seats(db, booking_id)
    return _to_booking_out(loaded)


async def list_my_bookings(
    db: AsyncSession, user_id: UUID, page: int = 1, size: int = 20
) -> tuple[list[BookingOut], int]:
    base_stmt = select(Booking).where(Booking.user_id == user_id)
    total = await db.scalar(select(func.count()).select_from(base_stmt.subquery())) or 0
    bookings = (
        await db.scalars(
            base_stmt.options(selectinload(Booking.show_seats).selectinload(ShowSeat.seat))
            .order_by(Booking.created_at.desc())
            .offset((page - 1) * size)
            .limit(size)
        )
    ).all()
    return [_to_booking_out(b) for b in bookings], int(total)


async def get_my_booking(db: AsyncSession, user_id: UUID, booking_id: UUID) -> BookingOut:
    booking = await _load_booking_with_seats(db, booking_id)
    if booking.user_id != user_id:
        raise ForbiddenError("FORBIDDEN", "You do not have access to this booking.")
    return _to_booking_out(booking)


async def cancel_booking(db: AsyncSession, user_id: UUID, booking_id: UUID) -> CancelBookingOut:
    now = datetime.now(timezone.utc)
    show_id: UUID

    async with db.begin():
        booking = await db.scalar(select(Booking).where(Booking.id == booking_id).with_for_update())
        if not booking:
            raise NotFoundError("BOOKING_NOT_FOUND", "Booking not found.")
        if booking.user_id != user_id:
            raise ForbiddenError("FORBIDDEN", "You do not have access to this booking.")
        if booking.status == "CANCELLED":
            raise ConflictError("ALREADY_CANCELLED", "Booking is already cancelled.")
        if booking.status not in ("CONFIRMED", "PENDING"):
            raise BadRequestError(
                "CANNOT_CANCEL", f"Cannot cancel booking with status {booking.status}."
            )

        show = await db.get(Show, booking.show_id)
        if not show:
            raise NotFoundError("SHOW_NOT_FOUND", "Show not found.")

        if booking.status == "CONFIRMED":
            refund_pct, refund_amount = calculate_refund(
                booking.total_amount,
                show.start_time,
                now,
                cutoff_hours=settings.CANCEL_CUTOFF_HOURS,
            )
            payments = (
                await db.scalars(
                    select(Payment).where(
                        Payment.booking_id == booking.id, Payment.status == "SUCCESS"
                    )
                )
            ).all()
            for p in payments:
                p.status = "REFUNDED"
        else:
            refund_pct = 0
            refund_amount = Decimal("0.00")

        seats = (
            await db.scalars(
                select(ShowSeat)
                .where(ShowSeat.booking_id == booking.id)
                .order_by(ShowSeat.id)
                .with_for_update()
            )
        ).all()
        for s in seats:
            s.status = "AVAILABLE"
            s.locked_by = None
            s.locked_until = None
            s.booking_id = None
            s.version += 1

        booking.status = "CANCELLED"
        booking.cancelled_at = now
        show_id = booking.show_id

    await invalidate_seat_cache(show_id)
    return CancelBookingOut(
        booking_id=booking_id,
        status="CANCELLED",
        refund_percentage=refund_pct,
        refund_amount=refund_amount,
        cancelled_at=now,
    )


async def cancel_show_and_refund(db: AsyncSession, show_id: UUID) -> Show:
    now = datetime.now(timezone.utc)
    async with db.begin():
        show = await db.scalar(select(Show).where(Show.id == show_id).with_for_update())
        if not show:
            raise NotFoundError("SHOW_NOT_FOUND", "Show not found.")
        if show.status == "CANCELLED":
            return show

        show.status = "CANCELLED"

        bookings = (
            await db.scalars(
                select(Booking)
                .where(Booking.show_id == show_id, Booking.status.in_(["PENDING", "CONFIRMED"]))
                .with_for_update()
            )
        ).all()

        booking_ids = [b.id for b in bookings]
        for b in bookings:
            b.status = "CANCELLED"
            b.cancelled_at = now

        if booking_ids:
            payments = (
                await db.scalars(
                    select(Payment).where(
                        Payment.booking_id.in_(booking_ids), Payment.status == "SUCCESS"
                    )
                )
            ).all()
            for p in payments:
                p.status = "REFUNDED"

            seats = (
                await db.scalars(
                    select(ShowSeat).where(ShowSeat.booking_id.in_(booking_ids)).with_for_update()
                )
            ).all()
            for s in seats:
                s.status = "AVAILABLE"
                s.locked_by = None
                s.locked_until = None
                s.booking_id = None
                s.version += 1

    await invalidate_seat_cache(show_id)
    return show
