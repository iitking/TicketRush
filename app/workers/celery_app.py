from celery import Celery

from app.core.config import settings

celery = Celery(
    "ticketrush",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=["app.workers.tasks"],
)

celery.conf.beat_schedule = {
    "expire-pending-bookings": {
        "task": "app.workers.tasks.expire_pending_bookings",
        "schedule": 30.0,
    },
}
celery.conf.timezone = "UTC"
