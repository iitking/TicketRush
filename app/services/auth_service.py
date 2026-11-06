from uuid import UUID

import jwt
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import ConflictError, UnauthorizedError
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.schemas.auth import TokenResponse


async def register_user(db: AsyncSession, name: str, email: str, password: str) -> User:
    normalized_email = email.strip().lower()
    existing = await db.scalar(select(User).where(User.email == normalized_email))
    if existing:
        raise ConflictError("EMAIL_EXISTS", "An account with this email already exists.")

    user = User(
        name=name.strip(),
        email=normalized_email,
        password_hash=hash_password(password),
        role="USER",
    )
    db.add(user)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise ConflictError("EMAIL_EXISTS", "An account with this email already exists.")
    await db.refresh(user)
    return user


async def authenticate_user(db: AsyncSession, email: str, password: str) -> TokenResponse:
    normalized_email = email.strip().lower()
    user = await db.scalar(select(User).where(User.email == normalized_email))
    if not user or not user.is_active or not verify_password(password, user.password_hash):
        raise UnauthorizedError("INVALID_CREDENTIALS", "Invalid email or password.")

    return TokenResponse(
        access_token=create_access_token(user.id, user.role),
        refresh_token=create_refresh_token(user.id, user.role),
    )


async def refresh_tokens(db: AsyncSession, refresh_token: str) -> TokenResponse:
    try:
        payload = decode_token(refresh_token)
    except jwt.PyJWTError:
        raise UnauthorizedError("INVALID_TOKEN", "Invalid or expired refresh token.")

    if payload.get("type") != "refresh":
        raise UnauthorizedError("INVALID_TOKEN", "Invalid token type.")

    try:
        user_id = UUID(payload["sub"])
    except (KeyError, ValueError):
        raise UnauthorizedError("INVALID_TOKEN", "Invalid token subject.")

    user = await db.get(User, user_id)
    if not user or not user.is_active:
        raise UnauthorizedError("INVALID_TOKEN", "User not found or inactive.")

    return TokenResponse(
        access_token=create_access_token(user.id, user.role),
        refresh_token=create_refresh_token(user.id, user.role),
    )
