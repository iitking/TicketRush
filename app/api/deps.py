import time
from uuid import UUID

import jwt
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.exceptions import ForbiddenError, RateLimitError, UnauthorizedError
from app.core.redis import get_redis
from app.core.security import decode_token
from app.db.session import get_db
from app.models.user import User

bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> User:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise UnauthorizedError("MISSING_TOKEN", "Authentication credentials were not provided.")

    try:
        payload = decode_token(credentials.credentials)
    except jwt.PyJWTError:
        raise UnauthorizedError("INVALID_TOKEN", "Invalid or expired access token.")

    if payload.get("type") != "access":
        raise UnauthorizedError("INVALID_TOKEN", "Invalid token type.")

    try:
        user_id = UUID(payload["sub"])
    except (KeyError, ValueError):
        raise UnauthorizedError("INVALID_TOKEN", "Invalid token subject.")

    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise UnauthorizedError("INVALID_TOKEN", "User not found or inactive.")

    # Close the implicit read transaction so service-level `async with db.begin():` works cleanly
    db.expunge(user)
    await db.rollback()
    return user


async def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "ADMIN":
        raise ForbiddenError("ADMIN_REQUIRED", "Admin privileges are required.")
    return user


async def rate_limit(request: Request, redis=Depends(get_redis)) -> None:
    client_host = request.client.host if request.client else "unknown"
    key = f"rl:{client_host}:{request.url.path}:{int(time.time() // 60)}"
    try:
        count = await redis.incr(key)
        if count == 1:
            await redis.expire(key, 60)
        if count > settings.RATE_LIMIT_PER_MINUTE:
            raise RateLimitError("RATE_LIMIT_EXCEEDED", "Too many requests. Please slow down.")
    except RedisError:
        # Fail open if Redis is temporarily unavailable
        pass
