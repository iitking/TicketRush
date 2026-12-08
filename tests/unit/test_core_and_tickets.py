import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from app.core.exceptions import BadRequestError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
    verify_webhook_signature,
)
from app.services.ticket_service import (
    calculate_refund,
    generate_qr_base64,
    generate_ticket_code,
)


def test_password_hashing():
    hashed = hash_password("Secret@123")
    assert hashed != "Secret@123"
    assert verify_password("Secret@123", hashed) is True
    assert verify_password("WrongPass", hashed) is False


def test_jwt_tokens():
    access = create_access_token("user-123", "USER")
    refresh = create_refresh_token("user-123", "USER")

    access_payload = decode_token(access)
    refresh_payload = decode_token(refresh)

    assert access_payload["sub"] == "user-123"
    assert access_payload["type"] == "access"
    assert refresh_payload["type"] == "refresh"


def test_webhook_signature_verification():
    body = b'{"booking_id":"123","status":"SUCCESS"}'
    secret = "my-secret"
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()

    assert verify_webhook_signature(body, sig, secret) is True
    assert verify_webhook_signature(body, "bad-sig", secret) is False
    assert verify_webhook_signature(b"tampered", sig, secret) is False


def test_ticket_code_and_qr():
    code = generate_ticket_code()
    assert code.startswith("TR-")
    assert len(code) == 13

    qr = generate_qr_base64(code)
    assert isinstance(qr, str)
    assert len(qr) > 50


def test_calculate_refund_rules():
    now = datetime.now(timezone.utc)

    pct, amount = calculate_refund(Decimal("500.00"), now + timedelta(hours=30), now)
    assert pct == 100
    assert amount == Decimal("500.00")

    pct, amount = calculate_refund(Decimal("500.00"), now + timedelta(hours=10), now)
    assert pct == 50
    assert amount == Decimal("250.00")

    with pytest.raises(BadRequestError):
        calculate_refund(Decimal("500.00"), now + timedelta(minutes=45), now)
