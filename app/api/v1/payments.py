import json
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.exceptions import BadRequestError, UnauthorizedError
from app.core.security import verify_webhook_signature
from app.db.session import get_db
from app.models.user import User
from app.schemas.payment import PaymentInitiateOut, WebhookPayload
from app.services import payment_service

router = APIRouter(tags=["Payments"])


@router.post(
    "/bookings/{booking_id}/payments",
    response_model=PaymentInitiateOut,
    status_code=status.HTTP_201_CREATED,
)
async def initiate_payment(
    booking_id: UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await payment_service.initiate_payment(db, current_user.id, booking_id)


@router.post("/payments/webhook")
async def payment_webhook(
    request: Request,
    x_signature: str = Header(..., alias="X-Signature"),
    db: AsyncSession = Depends(get_db),
):
    raw_body = await request.body()
    if not verify_webhook_signature(raw_body, x_signature, settings.PAYMENT_WEBHOOK_SECRET):
        raise UnauthorizedError("INVALID_SIGNATURE", "Invalid webhook signature.")

    try:
        raw_json = json.loads(raw_body)
        validated = WebhookPayload(**raw_json)
    except Exception as exc:
        raise BadRequestError("INVALID_PAYLOAD", f"Invalid webhook payload: {exc}")

    await payment_service.handle_webhook_event(db, validated.model_dump(mode="json"))
    return {"ok": True}
