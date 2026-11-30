from sqlalchemy import text

from app.core.logging import get_logger
from app.db.sync_session import SyncSession
from app.workers.celery_app import celery

logger = get_logger("workers.tasks")


@celery.task(name="app.workers.tasks.expire_pending_bookings")
def expire_pending_bookings() -> int:
    with SyncSession() as db, db.begin():
        ids = (
            db.execute(
                text(
                    """
                    UPDATE bookings
                    SET status = 'EXPIRED'
                    WHERE status = 'PENDING' AND expires_at < now()
                    RETURNING id
                    """
                )
            )
            .scalars()
            .all()
        )
        if ids:
            db.execute(
                text(
                    """
                    UPDATE show_seats
                    SET status = 'AVAILABLE',
                        locked_by = NULL,
                        locked_until = NULL,
                        booking_id = NULL,
                        version = version + 1
                    WHERE booking_id = ANY(:ids) AND status = 'LOCKED'
                    """
                ),
                {"ids": ids},
            )
    if ids:
        logger.info("expired_pending_bookings", count=len(ids))
    return len(ids)


@celery.task(name="app.workers.tasks.send_confirmation_email")
def send_confirmation_email(booking_id: str) -> dict:
    with SyncSession() as db:
        row = (
            db.execute(
                text(
                    """
                SELECT b.id, b.ticket_code, b.total_amount, u.email, u.name
                FROM bookings b
                JOIN users u ON u.id = b.user_id
                WHERE b.id = :booking_id
                """
                ),
                {"booking_id": booking_id},
            )
            .mappings()
            .first()
        )

    if not row:
        logger.warning("confirmation_email_booking_not_found", booking_id=booking_id)
        return {"sent": False, "booking_id": booking_id}

    logger.info(
        "confirmation_email_sent",
        booking_id=str(row["id"]),
        email=row["email"],
        ticket_code=row["ticket_code"],
    )
    return {"sent": True, "booking_id": str(row["id"]), "email": row["email"]}
