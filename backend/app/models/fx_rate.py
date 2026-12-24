"""Dated exchange rates against the euro, as published by the ECB."""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FxRate(Base):
    """Value of 1 EUR in ``currency`` on ``rate_date``. Public data, no tenant."""

    __tablename__ = "fx_rates"

    rate_date: Mapped[date] = mapped_column(Date, primary_key=True)
    currency: Mapped[str] = mapped_column(String(3), primary_key=True)
    units_per_eur: Mapped[Decimal] = mapped_column(Numeric(18, 8), nullable=False)
    # Last time the ECB confirmed these were its latest rates (naive UTC).
    fetched_at: Mapped[datetime] = mapped_column(nullable=False)
