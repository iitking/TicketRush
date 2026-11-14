import uuid
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import BadRequestError, ForbiddenError, NotFoundError
from app.core.logging import get_logger
from app.core.redis import invalidate_seat_cache
from app.models.booking import Booking
from app.models.payment import Payment
from app.models.show_seat import ShowSeat
from app.schemas.payment import PaymentInitiateOut
from app.services.ticket_service import generate_ticket_code

logger = get_logger("payment_service")


async def initiate_payment(db: AsyncSession, user_id: UUID, booking_id: UUID) -> PaymentInitiateOut:
    booking = await db.get(Booking, booking_id)
    if not booking:
        raise NotFoundError("BOOKING_NOT_FOUND", "Booking not found.")
    if booking.user_id != user_id:
        raise ForbiddenError("FORBIDDEN", "You do not have access to this booking.")
    if booking.status != "PENDING":
        raise BadRequestError(
            "BOOKING_NOT_PENDING",
            f"Cannot initiate payment for booking with status {booking.status}.",
        )
    if booking.expires_at <= datetime.now(timezone.utc):
        raise BadRequestError("BOOKING_EXPIRED", "Booking hold has expired.")

    provider_payment_id = f"mockpay_{uuid.uuid4().hex[:16]}"
    payment = Payment(
        booking_id=booking.id,
        provider="mockpay",
        provider_payment_id=provider_payment_id,
        amount=booking.amount if hasattr(booking, "amount") else booking.total_amount,
        status="INITIATED",
    )
    db.add(payment)
    await db.commit()
    await db.refresh(payment)

    return PaymentInitiateOut(
        id=payment.id,
        booking_id=payment.booking_id,
        provider=payment.provider,
        provider_payment_id=payment.provider_payment_id,
        amount=payment.amount,
        status=payment.status,
        payment_url=f"/mock-checkout/{provider_payment_id}",
    )


async def _record_payment(
    db: AsyncSession,
    booking_id: UUID,
    payload: dict,
    status: str,
) -> None:
    provider_payment_id = payload["provider_payment_id"]
    payment = await db.scalar(
        select(Payment).where(Payment.provider_payment_id == provider_payment_id)
    )
    if payment:
        payment.status = status
        payment.raw_payload = payload
    else:
        db.add(
            Payment(
                booking_id=booking_id,
                provider="mockpay",
                provider_payment_id=provider_payment_id,
                amount=Decimal(str(payload["amount"])),
                status=status,
                raw_payload=payload,
            )
        )


async def handle_webhook_event(db: AsyncSession, payload: dict) -> None:
    booking_id = UUID(str(payload["booking_id"]))
    show_id: UUID | None = None
    confirmed_booking_id: UUID | None = None

    async with db.begin():
        booking = await db.scalar(select(Booking).where(Booking.id == booking_id).with_for_update())
        if not booking:
            raise NotFoundError("BOOKING_NOT_FOUND", "Booking not found.")

        if booking.status == "CONFIRMED":
            return

        show_id = booking.show_id
        amount = Decimal(str(payload["amount"]))

        if payload["status"] != "SUCCESS":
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
            booking.cancelled_at = datetime.now(timezone.utc)
            await _record_payment(db, booking.id, payload, "FAILED")
            return

        if amount != booking.total_amount:
            logger.warning(
                "webhook_amount_mismatch",
                booking_id=str(booking.id),
                expected=str(booking.total_amount),
                received=str(amount),
            )
            raise BadRequestError("AMOUNT_MISMATCH", "Payment amount does not match booking total.")

        seats = (
            await db.scalars(
                select(ShowSeat)
                .where(ShowSeat.booking_id == booking.id)
                .order_by(ShowSeat.id)
                .with_for_update()
            )
        ).all()

        still_ours = len(seats) > 0 and all(s.booking_id == booking.id for s in seats)

        if booking.status == "PENDING" or (booking.status == "EXPIRED" and still_ours):
            for s in seats:
                s.status = "BOOKED"
                s.locked_until = None
                s.version += 1
            booking.status = "CONFIRMED"
            booking.ticket_code = generate_ticket_code()
            await _record_payment(db, booking.id, payload, "SUCCESS")
            confirmed_booking_id = booking.id
        else:
            await _record_payment(db, booking.id, payload, "REFUND_REQUIRED")

    if show_id is not None:
        await invalidate_seat_cache(show_id)

    if confirmed_booking_id is not None:
        try:
            from app.workers.tasks import send_confirmation_email

            send_confirmation_email.delay(str(confirmed_booking_id))
        except Exception:
            # Do not fail webhook response if broker is unavailable in tests/dev
            logger.warning("email_enqueue_failed", booking_id=str(confirmed_booking_id))
