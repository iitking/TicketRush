import os
import uuid
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.redis import get_redis_client
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.user import User

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", settings.DATABASE_URL)


@pytest_asyncio.fixture(scope="session")
async def test_engine():
    engine = create_async_engine(TEST_DATABASE_URL, pool_size=20, max_overflow=10)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(test_engine) -> AsyncGenerator[AsyncSession, None]:
    session_factory = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with session_factory() as session:
        yield session

    # Truncate all tables after each test so concurrency tests can use real commits
    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE payments, show_seats, bookings, shows, events, seats, halls, venues, users CASCADE"
            )
        )

    try:
        await get_redis_client().flushdb()
    except Exception:
        pass


@pytest_asyncio.fixture
async def client(test_engine, db_session) -> AsyncGenerator[AsyncClient, None]:
    session_factory = async_sessionmaker(
        bind=test_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest_asyncio.fixture
async def admin_token(db_session: AsyncSession) -> str:
    admin = User(
        name="Admin",
        email=f"admin_{uuid.uuid4().hex[:8]}@ticketrush.dev",
        password_hash=hash_password("Admin@123"),
        role="ADMIN",
    )
    db_session.add(admin)
    await db_session.commit()
    return create_access_token(admin.id, admin.role)


@pytest_asyncio.fixture
async def make_users(db_session: AsyncSession):
    async def _make(count: int) -> list[str]:
        tokens: list[str] = []
        users: list[User] = []
        for _ in range(count):
            u = User(
                name="Test User",
                email=f"user_{uuid.uuid4().hex[:10]}@test.com",
                password_hash=hash_password("User@1234"),
                role="USER",
            )
            users.append(u)
        db_session.add_all(users)
        await db_session.commit()
        for u in users:
            tokens.append(create_access_token(u.id, u.role))
        return tokens

    return _make


@pytest_asyncio.fixture
async def seeded_show(client: AsyncClient, admin_token: str) -> dict:
    headers = {"Authorization": f"Bearer {admin_token}"}
    v = (
        await client.post(
            "/api/v1/admin/venues",
            headers=headers,
            json={"name": "Test IMAX", "city": "Bengaluru", "address": "MG Road"},
        )
    ).json()
    h = (
        await client.post(
            "/api/v1/admin/halls",
            headers=headers,
            json={"venue_id": v["id"], "name": "Screen 1", "rows_count": 4, "seats_per_row": 5},
        )
    ).json()
    e = (
        await client.post(
            "/api/v1/admin/events",
            headers=headers,
            json={
                "title": "Test Movie",
                "description": "Action",
                "category": "MOVIE",
                "language": "English",
                "duration_min": 120,
            },
        )
    ).json()
    start = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    s = (
        await client.post(
            "/api/v1/admin/shows",
            headers=headers,
            json={
                "event_id": e["id"],
                "hall_id": h["id"],
                "start_time": start,
                "base_price": "200.00",
            },
        )
    ).json()
    seats = (await client.get(f"/api/v1/shows/{s['id']}/seats")).json()
    return {"venue": v, "hall": h, "event": e, "show": s, "seats": seats}
