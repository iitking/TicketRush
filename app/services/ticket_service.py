import base64
import io
import secrets
from datetime import datetime, timedelta
from decimal import Decimal

import qrcode

from app.core.exceptions import BadRequestError


def generate_ticket_code() -> str:
    return f"TR-{secrets.token_hex(5).upper()}"


def generate_qr_base64(ticket_code: str) -> str:
    img = qrcode.make(ticket_code)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


def calculate_refund(
    total_amount: Decimal,
    show_start_time: datetime,
    now: datetime,
    cutoff_hours: int = 2,
) -> tuple[int, Decimal]:
    time_until_show = show_start_time - now
    if time_until_show < timedelta(hours=cutoff_hours):
        raise BadRequestError(
            "CANCEL_CUTOFF_PASSED",
            f"Cancellation is not allowed within {cutoff_hours} hours of show start.",
        )

    if time_until_show > timedelta(hours=24):
        pct = 100
        refund = total_amount
    else:
        pct = 50
        refund = (total_amount * Decimal("0.50")).quantize(Decimal("0.01"))

    return pct, refund
