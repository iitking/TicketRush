import asyncio
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from app.core.security import hash_password
from app.db.session import AsyncSessionLocal
from app.models.event import Event
from app.models.hall import Hall
from app.models.seat import Seat
from app.models.show import Show
from app.models.show_seat import ShowSeat
from app.models.user import User
from app.models.venue import Venue
from app.services.catalog_service import SEAT_MULTIPLIER


async def seed() -> None:
    async with AsyncSessionLocal() as db:
        existing_admin = await db.scalar(select(User).where(User.email == "admin@ticketrush.dev"))
        if existing_admin:
            print("Seed data already present. Skipping.")
            return

        admin = User(
            name="TicketRush Admin",
            email="admin@ticketrush.dev",
            password_hash=hash_password("Admin@123"),
            role="ADMIN",
        )
        user = User(
            name="Demo User",
            email="user@ticketrush.dev",
            password_hash=hash_password("User@1234"),
            role="USER",
        )
        db.add_all([admin, user])

        v1 = Venue(name="PVR IMAX Phoenix", city="Bengaluru", address="Whitefield Main Rd")
        v2 = Venue(name="INOX Megaplex", city="Mumbai", address="Malad West, Link Rd")
        db.add_all([v1, v2])
        await db.flush()

        halls_spec = [
            (v1.id, "IMAX Screen 1", 8, 12),
            (v1.id, "Gold Class 2", 6, 8),
            (v2.id, "Laser Screen 1", 8, 10),
        ]
        halls: list[Hall] = []
        hall_seats_map: dict = {}
        for venue_id, name, rows_count, seats_per_row in halls_spec:
            hall = Hall(
                venue_id=venue_id,
                name=name,
                rows_count=rows_count,
                seats_per_row=seats_per_row,
            )
            db.add(hall)
            await db.flush()
            halls.append(hall)

            seats: list[Seat] = []
            for r in range(rows_count):
                label = chr(ord("A") + r)
                if r >= rows_count - 2:
                    seat_type = "VIP"
                elif r >= rows_count - 5:
                    seat_type = "PREMIUM"
                else:
                    seat_type = "REGULAR"
                for n in range(1, seats_per_row + 1):
                    seats.append(
                        Seat(
                            hall_id=hall.id,
                            row_label=label,
                            seat_number=n,
                            seat_type=seat_type,
                        )
                    )
            db.add_all(seats)
            await db.flush()
            hall_seats_map[hall.id] = seats

        events_spec = [
            ("Interstellar: IMAX Re-Release", "Sci-fi epic in 70mm IMAX.", "MOVIE", "English", 169),
            ("Coldplay: Music of the Spheres", "Live stadium concert.", "CONCERT", "English", 150),
            ("IPL 2026: RCB vs MI", "T20 cricket clash.", "SPORTS", "English", 240),
            ("Hamilton: The Musical", "Award-winning Broadway theatre.", "THEATRE", "English", 165),
            ("Dune: Part Two", "Return to Arrakis.", "MOVIE", "English", 166),
        ]
        events: list[Event] = []
        for title, desc, cat, lang, dur in events_spec:
            ev = Event(
                title=title,
                description=desc,
                category=cat,
                language=lang,
                duration_min=dur,
            )
            db.add(ev)
            events.append(ev)
        await db.flush()

        now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
        first_show_id = None
        for day_offset in range(1, 8):
            for idx, ev in enumerate(events):
                hall = halls[(idx + day_offset) % len(halls)]
                start = now + timedelta(days=day_offset, hours=14 + (idx % 3) * 3)
                end = start + timedelta(minutes=ev.duration_min)
                base_price = Decimal("250.00") + Decimal(idx * 50)
                show = Show(
                    event_id=ev.id,
                    hall_id=hall.id,
                    start_time=start,
                    end_time=end,
                    base_price=base_price,
                    status="SCHEDULED",
                )
                db.add(show)
                await db.flush()
                if first_show_id is None:
                    first_show_id = show.id

                show_seats = [
                    ShowSeat(
                        show_id=show.id,
                        seat_id=s.id,
                        price=(base_price * SEAT_MULTIPLIER[s.seat_type]).quantize(Decimal("0.01")),
                        status="AVAILABLE",
                    )
                    for s in hall_seats_map[hall.id]
                ]
                db.add_all(show_seats)

        await db.commit()
        print(f"Seed complete! Sample show_id: {first_show_id}")


if __name__ == "__main__":
    asyncio.run(seed())
