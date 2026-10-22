from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    APP_NAME: str = "TicketRush"
    APP_ENV: str = "dev"
    DATABASE_URL: str = "postgresql+asyncpg://ticketrush:ticketrush@localhost:5432/ticketrush"
    SYNC_DATABASE_URL: str = "postgresql+psycopg2://ticketrush:ticketrush@localhost:5432/ticketrush"
    REDIS_URL: str = "redis://localhost:6379/0"

    JWT_SECRET: str = "change-me-to-a-long-random-string"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_MINUTES: int = 15
    REFRESH_TOKEN_DAYS: int = 7

    SEAT_HOLD_MINUTES: int = 10
    MAX_SEATS_PER_BOOKING: int = 6
    CANCEL_CUTOFF_HOURS: int = 2
    PAYMENT_WEBHOOK_SECRET: str = "change-me-too"
    RATE_LIMIT_PER_MINUTE: int = 60
    SEAT_MAP_CACHE_TTL_SECONDS: int = 5
    CORS_ORIGINS: list[str] = ["*"]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
