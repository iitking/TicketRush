import json
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from uuid import UUID

import redis.asyncio as aioredis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import NotFoundError
from app.core.redis import seat_map_cache_key
from app.models.event import Event
from app.models.hall import Hall
from app.models.seat import Seat
from app.models.show import Show
from app.models.show_seat import ShowSeat
from app.models.venue import Venue
from app.schemas.catalog import (
    EventCreate,
    HallCreate,
    ShowCreate,
    ShowSeatOut,
    VenueCreate,
)

SEAT_MULTIPLIER: dict[str, Decimal] = {
    "REGULAR": Decimal("1.00"),
    "PREMIUM": Decimal("1.50"),
    "VIP": Decimal("2.00"),
}


async def create_venue(db: AsyncSession, data: VenueCreate) -> Venue:
    venue = Venue(name=data.name, city=data.city, address=data.address)
    db.add(venue)
    await db.commit()
    await db.refresh(venue)
    return venue


async def create_hall(db: AsyncSession, data: HallCreate) -> Hall:
    venue = await db.get(Venue, data.venue_id)
    if not venue:
        raise NotFoundError("VENUE_NOT_FOUND", "Venue not found.")

    hall = Hall(
        venue_id=data.venue_id,
        name=data.name,
        rows_count=data.rows_count,
        seats_per_row=data.seats_per_row,
    )
    db.add(hall)
    await db.flush()

    seats: list[Seat] = []
    for r in range(data.rows_count):
        label = chr(ord("A") + r)
        if r >= data.rows_count - 2 and data.rows_count >= 4:
            seat_type = "VIP"
        elif r >= data.rows_count - 5 and data.rows_count >= 6:
            seat_type = "PREMIUM"
        else:
            seat_type = "REGULAR"

        for n in range(1, data.seats_per_row + 1):
            seats.append(
                Seat(
                    hall_id=hall.id,
                    row_label=label,
                    seat_number=n,
                    seat_type=seat_type,
                )
            )

    db.add_all(seats)
    await db.commit()
    await db.refresh(hall)
    return hall


async def create_event(db: AsyncSession, data: EventCreate) -> Event:
    event = Event(
        title=data.title,
        description=data.description,
        category=data.category,
        language=data.language,
        duration_min=data.duration_min,
        poster_url=data.poster_url,
    )
    db.add(event)
    await db.commit()
    await db.refresh(event)
    return event


async def create_show(db: AsyncSession, data: ShowCreate) -> Show:
    event = await db.get(Event, data.event_id)
    if not event:
        raise NotFoundError("EVENT_NOT_FOUND", "Event not found.")

    hall = await db.get(Hall, data.hall_id)
    if not hall:
        raise NotFoundError("HALL_NOT_FOUND", "Hall not found.")

    start_utc = (
        data.start_time.replace(tzinfo=timezone.utc)
        if data.start_time.tzinfo is None
        else data.start_time.astimezone(timezone.utc)
    )
    end_utc = start_utc + timedelta(minutes=event.duration_min)

    show = Show(
        event_id=event.id,
        hall_id=hall.id,
        start_time=start_utc,
        end_time=end_utc,
        base_price=data.base_price,
        status="SCHEDULED",
    )
    db.add(show)
    await db.flush()

    hall_seats = (await db.scalars(select(Seat).where(Seat.hall_id == hall.id))).all()
    show_seats = [
        ShowSeat(
            show_id=show.id,
            seat_id=seat.id,
            price=(data.base_price * SEAT_MULTIPLIER[seat.seat_type]).quantize(Decimal("0.01")),
            status="AVAILABLE",
        )
        for seat in hall_seats
    ]
    db.add_all(show_seats)
    await db.commit()
    await db.refresh(show)
    return show


async def list_events(
    db: AsyncSession,
    *,
    city: str | None = None,
    category: str | None = None,
    q: str | None = None,
    page: int = 1,
    size: int = 20,
) -> tuple[list[Event], int]:
    stmt = select(Event).where(Event.status == "ACTIVE")

    if category:
        stmt = stmt.where(Event.category == category.upper())
    if q:
        stmt = stmt.where(Event.title.ilike(f"%{q.strip()}%"))
    if city:
        stmt = (
            stmt.join(Show, Show.event_id == Event.id)
            .join(Hall, Hall.id == Show.hall_id)
            .join(Venue, Venue.id == Hall.venue_id)
            .where(func.lower(Venue.city) == city.strip().lower())
            .distinct()
        )

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    items = (
        await db.scalars(stmt.order_by(Event.title).offset((page - 1) * size).limit(size))
    ).all()
    return list(items), int(total)


async def get_event(db: AsyncSession, event_id: UUID) -> Event:
    event = await db.get(Event, event_id)
    if not event:
        raise NotFoundError("EVENT_NOT_FOUND", "Event not found.")
    return event


async def list_event_shows(
    db: AsyncSession,
    event_id: UUID,
    *,
    show_date: date | None = None,
    city: str | None = None,
) -> list[Show]:
    await get_event(db, event_id)
    stmt = select(Show).where(Show.event_id == event_id)

    if city:
        stmt = (
            stmt.join(Hall, Hall.id == Show.hall_id)
            .join(Venue, Venue.id == Hall.venue_id)
            .where(func.lower(Venue.city) == city.strip().lower())
        )
    if show_date:
        day_start = datetime.combine(show_date, time.min, tzinfo=timezone.utc)
        day_end = day_start + timedelta(days=1)
        stmt = stmt.where(Show.start_time >= day_start, Show.start_time < day_end)

    shows = (await db.scalars(stmt.order_by(Show.start_time))).all()
    return list(shows)


async def get_show(db: AsyncSession, show_id: UUID) -> Show:
    show = await db.get(Show, show_id)
    if not show:
        raise NotFoundError("SHOW_NOT_FOUND", "Show not found.")
    return show


async def get_seat_map(
    db: AsyncSession, show_id: UUID, redis_client: aioredis.Redis | None = None
) -> list[ShowSeatOut]:
    cache_key = seat_map_cache_key(show_id)
    if redis_client is not None:
        try:
            cached = await redis_client.get(cache_key)
            if cached:
                raw_items = json.loads(cached)
                return [ShowSeatOut(**item) for item in raw_items]
        except Exception:
            pass

    await get_show(db, show_id)
    now = datetime.now(timezone.utc)

    rows = (
        await db.execute(
            select(ShowSeat, Seat)
            .join(Seat, Seat.id == ShowSeat.seat_id)
            .where(ShowSeat.show_id == show_id)
            .order_by(Seat.row_label, Seat.seat_number)
        )
    ).all()

    result: list[ShowSeatOut] = []
    for ss, seat in rows:
        effective_status = ss.status
        if ss.status == "LOCKED" and ss.locked_until is not None and ss.locked_until < now:
            effective_status = "AVAILABLE"

        result.append(
            ShowSeatOut(
                id=ss.id,
                seat_id=ss.seat_id,
                row_label=seat.row_label,
                seat_number=seat.seat_number,
                seat_type=seat.seat_type,
                price=ss.price,
                status=effective_status,
            )
        )

    if redis_client is not None:
        try:
            payload = [item.model_dump(mode="json") for item in result]
            await redis_client.set(
                cache_key,
                json.dumps(payload),
                ex=settings.SEAT_MAP_CACHE_TTL_SECONDS,
            )
        except Exception:
            pass

    return result
