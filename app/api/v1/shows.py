from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redis import get_redis
from app.db.session import get_db
from app.schemas.catalog import ShowOut, ShowSeatOut
from app.services import catalog_service

router = APIRouter(prefix="/shows", tags=["Catalog"])


@router.get("/{show_id}", response_model=ShowOut)
async def get_show(show_id: UUID, db: AsyncSession = Depends(get_db)):
    return await catalog_service.get_show(db, show_id)


@router.get("/{show_id}/seats", response_model=list[ShowSeatOut])
async def get_show_seats(
    show_id: UUID,
    db: AsyncSession = Depends(get_db),
    redis=Depends(get_redis),
):
    return await catalog_service.get_seat_map(db, show_id, redis_client=redis)
