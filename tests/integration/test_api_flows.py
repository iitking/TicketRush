import hashlib
import hmac
import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.show_seat import ShowSeat


def _sign(payload: dict) -> tuple[bytes, str]:
    raw = json.dumps(payload).encode()
    sig = hmac.new(settings.PAYMENT_WEBHOOK_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return raw, sig


@pytest.mark.asyncio
async def test_health(client: AsyncClient):
    res = await client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_auth_and_rbac(client: AsyncClient):
    reg = await client.post(
        "/api/v1/auth/register",
        json={"name": "Alice", "email": "alice@test.com", "password": "Password@123"},
    )
    assert reg.status_code == 201

    bad_login = await client.post(
        "/api/v1/auth/login",
        json={"email": "alice@test.com", "password": "wrong"},
    )
    assert bad_login.status_code == 401

    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "alice@test.com", "password": "Password@123"},
    )
    assert login.status_code == 200
    tokens = login.json()

    me = await client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
    )
    assert me.status_code == 200
    assert me.json()["email"] == "alice@test.com"

    # Regular user cannot access admin endpoints
    forbidden = await client.post(
        "/api/v1/admin/venues",
        headers={"Authorization": f"Bearer {tokens['access_token']}"},
        json={"name": "X", "city": "Y", "address": "Z"},
    )
    assert forbidden.status_code == 403


@pytest.mark.asyncio
async def test_booking_validation_and_idempotency(
    client: AsyncClient, make_users, seeded_show: dict
):
    [token] = await make_users(1)
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())}
    show_id = seeded_show["show"]["id"]
    seats = seeded_show["seats"]

    # More than 6 seats -> 400
    too_many = await client.post(
        "/api/v1/bookings",
        headers=headers,
        json={"show_id": show_id, "show_seat_ids": [s["id"] for s in seats[:7]]},
    )
    assert too_many.status_code == 400

    # Seat from another show / invalid id -> 400
    bad_seat = await client.post(
        "/api/v1/bookings",
        headers=headers,
        json={"show_id": show_id, "show_seat_ids": [str(uuid.uuid4())]},
    )
    assert bad_seat.status_code == 400

    # Valid booking + idempotent retry
    b1 = await client.post(
        "/api/v1/bookings",
        headers=headers,
        json={"show_id": show_id, "show_seat_ids": [seats[0]["id"], seats[1]["id"]]},
    )
    assert b1.status_code == 201

    b2 = await client.post(
        "/api/v1/bookings",
        headers=headers,
        json={"show_id": show_id, "show_seat_ids": [seats[0]["id"], seats[1]["id"]]},
    )
    assert b2.status_code == 201
    assert b1.json()["id"] == b2.json()["id"]


@pytest.mark.asyncio
async def test_payment_webhook_and_cancel_flow(
    client: AsyncClient, make_users, seeded_show: dict, db_session: AsyncSession
):
    [token1, token2] = await make_users(2)
    show_id = seeded_show["show"]["id"]
    seat_id = seeded_show["seats"][0]["id"]

    b = await client.post(
        "/api/v1/bookings",
        headers={"Authorization": f"Bearer {token1}", "Idempotency-Key": str(uuid.uuid4())},
        json={"show_id": show_id, "show_seat_ids": [seat_id]},
    )
    assert b.status_code == 201
    booking = b.json()

    # Initiate payment
    p = await client.post(
        f"/api/v1/bookings/{booking['id']}/payments",
        headers={"Authorization": f"Bearer {token1}"},
    )
    assert p.status_code == 201
    pay_data = p.json()

    # Invalid webhook signature -> 401
    payload = {
        "booking_id": booking["id"],
        "provider_payment_id": pay_data["provider_payment_id"],
        "status": "SUCCESS",
        "amount": booking["total_amount"],
    }
    raw, sig = _sign(payload)
    bad_wh = await client.post(
        "/api/v1/payments/webhook",
        content=raw,
        headers={"X-Signature": "invalid", "Content-Type": "application/json"},
    )
    assert bad_wh.status_code == 401

    # Wrong amount -> 400
    wrong_raw, wrong_sig = _sign({**payload, "amount": "1.00"})
    wrong_wh = await client.post(
        "/api/v1/payments/webhook",
        content=wrong_raw,
        headers={"X-Signature": wrong_sig, "Content-Type": "application/json"},
    )
    assert wrong_wh.status_code == 400

    # Valid webhook -> 200
    ok_wh = await client.post(
        "/api/v1/payments/webhook",
        content=raw,
        headers={"X-Signature": sig, "Content-Type": "application/json"},
    )
    assert ok_wh.status_code == 200

    # Duplicate webhook -> idempotent 200
    dup_wh = await client.post(
        "/api/v1/payments/webhook",
        content=raw,
        headers={"X-Signature": sig, "Content-Type": "application/json"},
    )
    assert dup_wh.status_code == 200

    # Check booking is CONFIRMED with ticket_code
    details = await client.get(
        f"/api/v1/bookings/{booking['id']}",
        headers={"Authorization": f"Bearer {token1}"},
    )
    assert details.status_code == 200
    assert details.json()["status"] == "CONFIRMED"
    assert details.json()["ticket_code"].startswith("TR-")

    # Another user cannot cancel user 1's booking
    other_cancel = await client.post(
        f"/api/v1/bookings/{booking['id']}/cancel",
        headers={"Authorization": f"Bearer {token2}"},
    )
    assert other_cancel.status_code == 403

    # User 1 cancels (>24h before show -> 100% refund)
    cancel = await client.post(
        f"/api/v1/bookings/{booking['id']}/cancel",
        headers={"Authorization": f"Bearer {token1}"},
    )
    assert cancel.status_code == 200
    assert cancel.json()["refund_percentage"] == 100

    # Cancel again -> 409
    cancel_again = await client.post(
        f"/api/v1/bookings/{booking['id']}/cancel",
        headers={"Authorization": f"Bearer {token1}"},
    )
    assert cancel_again.status_code == 409


@pytest.mark.asyncio
async def test_expired_hold_can_be_booked_by_another_user(
    client: AsyncClient, make_users, seeded_show: dict, db_session: AsyncSession
):
    [t1, t2] = await make_users(2)
    show_id = seeded_show["show"]["id"]
    seat_id = seeded_show["seats"][0]["id"]

    b1 = await client.post(
        "/api/v1/bookings",
        headers={"Authorization": f"Bearer {t1}", "Idempotency-Key": str(uuid.uuid4())},
        json={"show_id": show_id, "show_seat_ids": [seat_id]},
    )
    assert b1.status_code == 201

    # Simulate hold expiry
    await db_session.execute(
        update(ShowSeat)
        .where(ShowSeat.id == uuid.UUID(seat_id))
        .values(locked_until=datetime.now(timezone.utc) - timedelta(minutes=1))
    )
    await db_session.commit()

    b2 = await client.post(
        "/api/v1/bookings",
        headers={"Authorization": f"Bearer {t2}", "Idempotency-Key": str(uuid.uuid4())},
        json={"show_id": show_id, "show_seat_ids": [seat_id]},
    )
    assert b2.status_code == 201


@pytest.mark.asyncio
async def test_admin_cancel_show(
    client: AsyncClient, admin_token: str, make_users, seeded_show: dict
):
    [t1] = await make_users(1)
    show_id = seeded_show["show"]["id"]
    seat_id = seeded_show["seats"][0]["id"]

    b = await client.post(
        "/api/v1/bookings",
        headers={"Authorization": f"Bearer {t1}", "Idempotency-Key": str(uuid.uuid4())},
        json={"show_id": show_id, "show_seat_ids": [seat_id]},
    )
    assert b.status_code == 201

    res = await client.patch(
        f"/api/v1/admin/shows/{show_id}/cancel",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert res.status_code == 200
    assert res.json()["status"] == "CANCELLED"

    # Seat should be AVAILABLE again
    seats = (await client.get(f"/api/v1/shows/{show_id}/seats")).json()
    target = next(s for s in seats if s["id"] == seat_id)
    assert target["status"] == "AVAILABLE"


@pytest.mark.asyncio
async def test_catalog_refresh_bookings_and_revenue_report(
    client: AsyncClient, admin_token: str, seeded_show: dict
):
    # Register + login + refresh
    await client.post(
        "/api/v1/auth/register",
        json={"name": "Bob", "email": "bob@test.com", "password": "Password@123"},
    )
    login = await client.post(
        "/api/v1/auth/login",
        json={"email": "bob@test.com", "password": "Password@123"},
    )
    assert login.status_code == 200
    refresh_token = login.json()["refresh_token"]

    refreshed = await client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": refresh_token},
    )
    assert refreshed.status_code == 200
    bob_token = refreshed.json()["access_token"]

    # Catalog endpoints
    events = await client.get("/api/v1/events?city=Bengaluru&category=MOVIE&q=Test")
    assert events.status_code == 200
    assert events.json()["total"] == 1

    event_id = seeded_show["event"]["id"]
    show_id = seeded_show["show"]["id"]
    assert (await client.get(f"/api/v1/events/{event_id}")).status_code == 200
    assert (await client.get(f"/api/v1/events/{event_id}/shows?city=Bengaluru")).status_code == 200
    assert (await client.get(f"/api/v1/shows/{show_id}")).status_code == 200

    # Create + confirm booking, then check GET /bookings and admin revenue report
    seat_id = seeded_show["seats"][0]["id"]
    b = await client.post(
        "/api/v1/bookings",
        headers={"Authorization": f"Bearer {bob_token}", "Idempotency-Key": str(uuid.uuid4())},
        json={"show_id": show_id, "show_seat_ids": [seat_id]},
    )
    assert b.status_code == 201
    booking = b.json()

    raw, sig = _sign(
        {
            "booking_id": booking["id"],
            "provider_payment_id": f"pay_{uuid.uuid4().hex[:10]}",
            "status": "SUCCESS",
            "amount": booking["total_amount"],
        }
    )
    wh = await client.post(
        "/api/v1/payments/webhook",
        content=raw,
        headers={"X-Signature": sig, "Content-Type": "application/json"},
    )
    assert wh.status_code == 200

    my_bookings = await client.get(
        "/api/v1/bookings", headers={"Authorization": f"Bearer {bob_token}"}
    )
    assert my_bookings.status_code == 200
    assert my_bookings.json()["total"] == 1

    report = await client.get(
        "/api/v1/admin/reports/revenue",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert report.status_code == 200
    assert report.json()["confirmed_bookings"] == 1


@pytest.mark.asyncio
async def test_rate_limit_exceeded(client: AsyncClient, monkeypatch):
    from app.core.redis import get_redis_client

    try:
        await get_redis_client().ping()
    except Exception:
        pytest.skip("Redis not running locally")

    monkeypatch.setattr(settings, "RATE_LIMIT_PER_MINUTE", 2)
    for _ in range(2):
        await client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@test.com", "password": "wrong"},
        )
    res = await client.post(
        "/api/v1/auth/login",
        json={"email": "nobody@test.com", "password": "wrong"},
    )
    assert res.status_code == 429
