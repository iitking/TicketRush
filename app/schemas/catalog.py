from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class VenueCreate(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    city: str = Field(min_length=1, max_length=100)
    address: str = Field(min_length=1)


class VenueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    city: str
    address: str


class HallCreate(BaseModel):
    venue_id: UUID
    name: str = Field(min_length=1, max_length=100)
    rows_count: int = Field(ge=1, le=26)
    seats_per_row: int = Field(ge=1, le=50)


class HallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    venue_id: UUID
    name: str
    rows_count: int
    seats_per_row: int


class EventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = ""
    category: Literal["MOVIE", "CONCERT", "SPORTS", "THEATRE"]
    language: str = Field(default="English", min_length=1, max_length=50)
    duration_min: int = Field(ge=1, le=1000)
    poster_url: str | None = Field(default=None, max_length=500)


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str
    description: str
    category: str
    language: str
    duration_min: int
    poster_url: str | None
    status: str


class PaginatedEvents(BaseModel):
    items: list[EventOut]
    total: int
    page: int
    size: int


class ShowCreate(BaseModel):
    event_id: UUID
    hall_id: UUID
    start_time: datetime
    base_price: Decimal = Field(gt=0, max_digits=10, decimal_places=2)


class ShowOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_id: UUID
    hall_id: UUID
    start_time: datetime
    end_time: datetime
    base_price: Decimal
    status: str


class ShowSeatOut(BaseModel):
    id: UUID
    seat_id: UUID
    row_label: str
    seat_number: int
    seat_type: str
    price: Decimal
    status: str
