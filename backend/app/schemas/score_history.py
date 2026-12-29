"""API schemas of the health score history (V1-02).

Free / paid (master plan, section 11):
- free: the latest score only. ``change`` is withheld too: the difference would
  give the previous score away;
- paid: one point per week with a scan, and the change since the week before.
"""

from datetime import date
from decimal import Decimal

from pydantic import BaseModel

from app.domain.score_history import ChangeReason, Comparison
from app.schemas.action import HealthScoreOut


class ScorePointOut(HealthScoreOut):
    # Monday of the week this score stands for.
    week: date


class ScoreChangeOut(BaseModel):
    comparison: Comparison
    # Everything below is null or 0 unless ``comparison`` is "compared".
    previous_date: date | None
    delta: int | None
    # Null when the score did not move.
    reason: ChangeReason | None
    findings_resolved: int
    new_findings: int
    # Per month. Null when an amount cannot be converted.
    savings_realized: Decimal | None
    currency: str


class ScoreHistoryOut(BaseModel):
    redacted: bool
    # Oldest first. A week without a scan is absent, never filled in.
    points: list[ScorePointOut]
    change: ScoreChangeOut | None
