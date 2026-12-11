# TicketRush

[![CI](https://github.com/iitking/TicketRush/actions/workflows/ci.yml/badge.svg)](https://github.com/iitking/TicketRush/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)

Ticket booking backend built with **FastAPI**, **PostgreSQL**, **Redis**, and **Celery**. Designed around atomic seat locking so concurrent booking requests for the same seat cannot double-book.

---

## Architecture

```mermaid
flowchart LR
    C[Client] --> API[FastAPI]
    API --> PG[(PostgreSQL)]
    API --> R[(Redis)]
    API -- enqueue --> R
    W[Celery Worker] -- consume --> R
    B[Celery Beat] -- every 30s --> R
    W --> PG
    PG2[Payment Gateway] -- webhook --> API
```

The codebase follows a `router -> service -> model` split:
- `app/api/v1/` — HTTP validation, auth dependencies, and response serialization
- `app/services/` — transaction boundaries, locking, idempotency, and refund rules
- `app/models/` — SQLAlchemy 2.0 ORM models and constraints
- `app/workers/` — Celery tasks for expiring unpaid holds and sending confirmations

---

## Concurrency & Booking Flow

```mermaid
sequenceDiagram
    participant U as User
    participant A as API
    participant DB as PostgreSQL
    participant G as Payment Gateway
    participant W as Celery Worker

    U->>A: GET /api/v1/shows/{id}/seats
    A-->>U: Seat map
    U->>A: POST /api/v1/bookings (Idempotency-Key)
    A->>DB: BEGIN -> SELECT ... ORDER BY id FOR UPDATE -> LOCKED
    DB-->>A: Committed
    A-->>U: 201 PENDING (10 min hold)
    U->>A: POST /api/v1/bookings/{id}/payments
    A->>G: Initiate payment
    G->>A: POST /api/v1/payments/webhook (X-Signature HMAC)
    A->>DB: BEGIN -> CONFIRMED + seats BOOKED
    A->>W: Enqueue confirmation email
    A-->>G: 200 OK
```

How double-booking is prevented:
1. Seat rows in `show_seats` are locked in a deterministic order (`ORDER BY id FOR UPDATE`) inside a single transaction. Concurrent transactions wait for the row lock and then see the updated status (`409 Conflict`).
2. `UNIQUE (show_id, seat_id)` enforces one inventory row per seat per show at the schema level.
3. `UNIQUE (user_id, idempotency_key)` on `bookings` makes client retries safe.
4. Expired locks (`locked_until < now()`) are treated as available during booking queries, and a Celery Beat job cleans them up every 30 seconds.
5. Redis caches the seat map for 5 seconds and is invalidated on hold, confirm, cancel, and expiry. PostgreSQL remains the source of truth.

---

## Tech Stack

| Layer | Choice |
|---|---|
| API | FastAPI, Pydantic v2, Uvicorn |
| Database | PostgreSQL 16, SQLAlchemy 2.0 (async) + `asyncpg`, Alembic |
| Cache & Broker | Redis 7 |
| Background Jobs | Celery + Celery Beat (`psycopg2` sync engine) |
| Auth | PyJWT (access + refresh tokens), Argon2 (`argon2-cffi`) |
| Testing | `pytest`, `pytest-asyncio`, `httpx`, Locust |
| CI & Tooling | Docker Compose, Ruff, GitHub Actions |

---

## API Overview

Base prefix: `/api/v1` · Swagger UI: `/docs` · Postman collection: [docs/postman_collection.json](docs/postman_collection.json)

| Group | Method | Endpoint | Notes |
|---|---|---|---|
| System | `GET` | `/health` | Liveness check |
| System | `GET` | `/ready` | Checks PostgreSQL and Redis connectivity |
| Auth | `POST` | `/auth/register` | Create user account (rate-limited) |
| Auth | `POST` | `/auth/login` | Issue access & refresh JWTs (rate-limited) |
| Auth | `POST` | `/auth/refresh` | Refresh access token |
| Users | `GET` | `/users/me` | Current user profile |
| Catalog | `GET` | `/events` | Filter by `city`, `category`, `q`, `page`, `size` |
| Catalog | `GET` | `/events/{id}` | Event details |
| Catalog | `GET` | `/events/{id}/shows` | Shows for an event (`date`, `city`) |
| Catalog | `GET` | `/shows/{id}` | Show details |
| Catalog | `GET` | `/shows/{id}/seats` | Seat map (Redis-cached, 5s TTL) |
| Bookings | `POST` | `/bookings` | Hold up to 6 seats (`Idempotency-Key` header) |
| Bookings | `GET` | `/bookings` | Paginated user bookings |
| Bookings | `GET` | `/bookings/{id}` | Booking details with ticket code & QR |
| Bookings | `POST` | `/bookings/{id}/cancel` | Cancel booking (100% >24h, 50% 2-24h, blocked <2h) |
| Payments | `POST` | `/bookings/{id}/payments` | Initiate payment |
| Payments | `POST` | `/payments/webhook` | HMAC-SHA256 signed webhook (`X-Signature`) |
| Admin | `POST` | `/admin/venues` | Create venue |
| Admin | `POST` | `/admin/halls` | Create hall & generate seats |
| Admin | `POST` | `/admin/events` | Create event |
| Admin | `POST` | `/admin/shows` | Create show & generate `show_seats` |
| Admin | `PATCH` | `/admin/shows/{id}/cancel` | Cancel show & refund bookings |
| Admin | `GET` | `/admin/reports/revenue` | Confirmed booking count & revenue (`from`, `to`) |

---

## Running Locally

### Docker Compose

```bash
cp .env.example .env
# Update JWT_SECRET and PAYMENT_WEBHOOK_SECRET in .env
docker compose up --build -d
docker compose exec api alembic upgrade head
docker compose exec api python -m scripts.seed
```

Swagger UI will be available at `http://localhost:8000/docs`.

Seeded accounts:
- Admin: `admin@ticketrush.dev` / `Admin@123`
- User: `user@ticketrush.dev` / `User@1234`

### Tests & Linting

```bash
ruff check . && ruff format --check .
docker compose exec api pytest -q --cov=app --cov-report=term-missing
```

### Load Testing

```bash
make load
```

Open `http://localhost:8089` to run Locust against `http://localhost:8000`. After a run, verify there are no duplicate bookings:

```sql
SELECT show_id, seat_id, COUNT(*)
FROM show_seats
WHERE status = 'BOOKED'
GROUP BY show_id, seat_id
HAVING COUNT(*) > 1;
```

### Verified Test & Benchmark Results

- **Test Suite (`pytest`)**: **13 passed** (5 unit, 6 integration, 2 concurrency including 50 concurrent users competing for 1 seat), **73% coverage** (`app/`).
- **Linter**: `ruff check .` and `ruff format --check .` clean (62 files).
- **Locust Load Test** (100 concurrent users, 20/s ramp-up, 15s, single Uvicorn worker against local PostgreSQL 16):
  - **Total throughput**: 1,034 requests (`78.85 req/s`)
  - **`POST /api/v1/bookings`**: median **11 ms**, p95 **600 ms** (1 expected `409 Conflict` on simultaneous seat pick)
  - **`GET /api/v1/shows/{id}/seats`**: median **9 ms**, p95 **1,300 ms**
  - **Aggregated**: median **54 ms**, p95 **1,700 ms** (includes Argon2 `register`/`login` during user ramp-up)
  - **Double-booking SQL check**: `0 rows` returned (0 double bookings)

---

---

## 👨‍💻 Author

<div align="center">
  <a href="https://github.com/iitking">
    <img src="https://github.com/iitking.png" width="115" height="115" alt="Nivesh Kumar Meena" style="border-radius: 50%;">
  </a>
  <h3><strong>Nivesh Kumar Meena</strong></h3>
  <p><strong>AI Systems Architect · MLOps Engineer</strong> | B.Tech Electrical Engineering, <strong>IIT Roorkee</strong></p>
  <p><em>Specializing in production-grade Agentic AI architectures, GraphRAG reasoning engines, and resilient RAGOps pipelines.</em></p>

  <p>
    <a href="https://www.linkedin.com/in/nivesh-kumar-meena-a31465221/"><img src="https://img.shields.io/badge/LinkedIn-0A66C2?style=for-the-badge&logo=linkedin&logoColor=white" alt="LinkedIn"></a>
    <a href="https://github.com/iitking"><img src="https://img.shields.io/badge/GitHub-181717?style=for-the-badge&logo=github&logoColor=white" alt="GitHub"></a>
    <a href="mailto:niveshkr149@gmail.com"><img src="https://img.shields.io/badge/Email-D14836?style=for-the-badge&logo=gmail&logoColor=white" alt="Email"></a>
  </p>
</div>

---

<div align="center">
  <sub>Released under the MIT License · © 2026 Nivesh Kumar Meena</sub>
</div>
