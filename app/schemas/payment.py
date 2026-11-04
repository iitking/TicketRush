from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class PaymentInitiateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    booking_id: UUID
    provider: str
    provider_payment_id: str
    amount: Decimal
    status: str
    payment_url: str


class WebhookPayload(BaseModel):
    booking_id: UUID
    provider_payment_id: str
    status: Literal["SUCCESS", "FAILED"]
    amount: Decimal
