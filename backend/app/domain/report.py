"""Monthly executive report: what it holds, and how its actions are picked (V1-03).

Pure rules, no database. ``ReportData`` carries figures and control ids; words
are added per language by ``app/reports``.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import TypeVar

from app.domain.enums import Severity
from app.domain.money import Money
from app.domain.score_history import ChangeReason

REPORT_LOCALES = ("en", "fr")
REPORT_ACTIONS = 3
SCORE_MONTHS = 6
RETENTION_MONTHS = 24

T = TypeVar("T")


@dataclass(frozen=True, order=True)
class Month:
    year: int
    month: int

    @classmethod
    def of(cls, day: date) -> "Month":
        return cls(day.year, day.month)

    @classmethod
    def parse(cls, period: str) -> "Month":
        year, month = period.split("-")
        return cls(int(year), int(month))

    def shift(self, months: int) -> "Month":
        index = self.year * 12 + self.month - 1 + months
        return Month(index // 12, index % 12 + 1)

    @property
    def period(self) -> str:
        """How a report stores its month: ``2026-12``."""
        return f"{self.year:04d}-{self.month:02d}"

    @property
    def start(self) -> datetime:
        return datetime.combine(date(self.year, self.month, 1), time.min)

    @property
    def end(self) -> datetime:
        """First instant after the month."""
        return self.shift(1).start


def last_closed(now: datetime) -> Month:
    return Month.of(now.date()).shift(-1)


@dataclass(frozen=True)
class MonthScore:
    month: Month
    # None: no complete scan that month. Never filled in.
    score: int | None


@dataclass(frozen=True)
class ReportAction:
    control_id: str
    title_en: str
    title_fr: str
    # Per month. None when an exchange rate is missing.
    saving: Money | None
    # Severity of every flaw the action closes, its own included.
    closes: tuple[Severity, ...]
    reversible: bool
    # Names a resource: for the PDF, never for the email.
    resource: str
    region: str | None
    owner: str | None


@dataclass(frozen=True)
class ReportData:
    month: Month
    organization: str | None
    is_demo: bool
    score: int
    score_partial: bool
    checks_incomplete: bool
    scores: tuple[MonthScore, ...]
    # Against the month before. None when there is nothing comparable.
    delta: int | None
    reason: ChangeReason | None
    findings_resolved: int
    new_findings: int
    # All per month. None when an exchange rate is missing.
    saved_total: Money | None
    saved_in_month: Money | None
    still_possible: Money | None
    flaws: dict[Severity, int]
    actions: tuple[ReportAction, ...]
    # Set when an amount was converted.
    fx_date: date | None
    providers: tuple[str, ...]
    accounts: int
    last_scan: date

    @property
    def identified(self) -> Money | None:
        if self.saved_total is None or self.still_possible is None:
            return None
        return self.saved_total + self.still_possible


def pick_actions(
    ranked: Sequence[T], brings_money: Callable[[T], bool], count: int = REPORT_ACTIONS
) -> list[T]:
    """The first actions of the priority list, with money in at least one.

    Flaws often fill the top of the list, and they save nothing. When none of
    the first ones does, the last leaves its place to the best ranked action
    that does (decision 44).
    """
    picked = list(ranked[:count])
    if any(brings_money(action) for action in picked):
        return picked
    best = next((action for action in ranked[count:] if brings_money(action)), None)
    return picked if best is None else [*picked[:-1], best]
