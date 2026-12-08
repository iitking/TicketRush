import asyncio
import uuid

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_only_one_user_gets_the_seat(client: AsyncClient, make_users, seeded_show: dict):
    tokens = await make_users(50)
    show_id = seeded_show["show"]["id"]
    seat_id = seeded_show["seats"][0]["id"]

    async def attempt(token: str):
        return await client.post(
            "/api/v1/bookings",
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
            json={"show_id": show_id, "show_seat_ids": [seat_id]},
        )

    results = await asyncio.gather(*(attempt(t) for t in tokens))
    codes = [r.status_code for r in results]

    assert codes.count(201) == 1
    assert codes.count(409) == 49


@pytest.mark.asyncio
async def test_overlapping_seat_sets_no_double_booking(
    client: AsyncClient, make_users, seeded_show: dict
):
    tokens = await make_users(10)
    show_id = seeded_show["show"]["id"]
    seats = seeded_show["seats"]

    # Overlapping pairs: (0,1), (1,2), (2,3), ...
    async def attempt(idx: int, token: str):
        pair = [seats[idx % 4]["id"], seats[(idx + 1) % 4]["id"]]
        return await client.post(
            "/api/v1/bookings",
            headers={"Authorization": f"Bearer {token}", "Idempotency-Key": str(uuid.uuid4())},
            json={"show_id": show_id, "show_seat_ids": pair},
        )

    results = await asyncio.gather(*(attempt(i, t) for i, t in enumerate(tokens)))
    booked_seat_ids: list[str] = []
    for r in results:
        if r.status_code == 201:
            booked_seat_ids.extend(s["id"] for s in r.json()["seats"])
        else:
            assert r.status_code == 409

    # No seat appears in two bookings
    assert len(booked_seat_ids) == len(set(booked_seat_ids))
