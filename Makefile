up:
	docker compose up --build -d

down:
	docker compose down

migrate:
	docker compose exec api alembic upgrade head

revision:
	docker compose exec api alembic revision --autogenerate -m "$(m)"

seed:
	docker compose exec api python -m scripts.seed

test:
	docker compose exec api pytest -q --cov=app

lint:
	ruff check . && ruff format --check .

load:
	locust -f scripts/locustfile.py --host http://localhost:8000
