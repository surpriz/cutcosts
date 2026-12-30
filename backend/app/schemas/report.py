"""API schemas of the executive report (V1-03).

Free / paid: reports are for paid plans only. A free plan gets an empty,
``redacted`` list, and 402 on everything else.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.domain.enums import ReportStatus

ReportLocale = Literal["en", "fr"]


class ReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    # Closed month, "2026-12".
    period: str
    locale: ReportLocale
    status: ReportStatus
    requested_at: datetime


class ReportSettingsOut(BaseModel):
    # Language of the monthly email and of its report.
    locale: ReportLocale
    can_change_locale: bool
    # Null for a member who is not an owner: only owners get the email.
    monthly_email: bool | None


class ReportListOut(BaseModel):
    redacted: bool
    # Most recent first.
    items: list[ReportOut]
    settings: ReportSettingsOut | None
    # Month a new report would cover, and whether a scan scored it.
    next_period: str | None
    can_generate: bool


class ReportRequestIn(BaseModel):
    locale: ReportLocale


class ReportSettingsIn(BaseModel):
    locale: ReportLocale | None = None
    monthly_email: bool | None = None
