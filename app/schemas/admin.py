from datetime import date
from decimal import Decimal

from pydantic import BaseModel


class RevenueReportOut(BaseModel):
    from_date: date | None
    to_date: date | None
    confirmed_bookings: int
    total_revenue: Decimal
