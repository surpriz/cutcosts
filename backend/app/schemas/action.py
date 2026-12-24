"""API schemas of the priority actions screen (V0-12).

Free / paid (master plan, section 11):
- both: latest health score, total saving, number of flaws by severity;
- free: the first 3 actions, resource and correction withheld (see
  ``app/schemas/finding.py``); ``hidden`` says how many more there are;
- paid: every action, every field.
"""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from app.schemas.finding import FindingOut


class HealthScoreOut(BaseModel):
    score: int
    risk_penalty: Decimal
    waste_penalty: Decimal
    # The monthly bill is unknown: the score only reflects risk.
    partial: bool
    date: date


class ClosedFlawOut(BaseModel):
    control_id: str
    title_en: str
    title_fr: str
    severity: str


class ActionOut(BaseModel):
    finding: FindingOut
    closes: list[ClosedFlawOut]
    # Saving in ``currency``: the organization's, or the billing currency when
    # no exchange rate is known.
    monthly_saving: Decimal
    currency: str
    priority_score: Decimal


class ActionPage(BaseModel):
    items: list[ActionOut]
    total: int
    limit: int
    offset: int
    redacted: bool
    hidden: int
    health_score: HealthScoreOut | None
    currency: str
    # Null when an amount cannot be converted: never a made-up total.
    total_monthly_saving: Decimal | None
    flaws_by_severity: dict[str, int]
    # Day of the ECB rates used, null when nothing was converted.
    fx_date: date | None
