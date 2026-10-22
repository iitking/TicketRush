from uuid import UUID

import redis.asyncio as aioredis

from app.core.config import settings

_redis_client: aioredis.Redis | None = None


def get_redis_client() -> aioredis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis_client


async def get_redis() -> aioredis.Redis:
    return get_redis_client()


async def close_redis() -> None:
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None


def seat_map_cache_key(show_id: UUID | str) -> str:
    return f"seatmap:{show_id}"


async def invalidate_seat_cache(show_id: UUID | str) -> None:
    try:
        client = get_redis_client()
        await client.delete(seat_map_cache_key(show_id))
    except Exception:
        # Cache invalidation failure should not break booking correctness
        pass
