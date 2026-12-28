"""Weekly history of the health score, and why it moved (V1-02).

Pure rules, no database. Two principles:
- a week without a scan has no point: nothing is filled in or averaged;
- a reason is only given when dated findings explain at least half of the move.
  A new bill, an ignored finding or a corrected environment leave no date
  behind: the reason is then ``OTHER``, never a guess.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import Enum

HISTORY_WEEKS = 52
_WEEK = timedelta(weeks=1)
_ZERO = Decimal("0")


def week_of(day: date) -> date:
    """Monday of the ISO week."""
    return day - timedelta(days=day.weekday())


@dataclass(frozen=True)
class DatedScore:
    """A stored health score, as the history needs it."""

    date: date
    score: int
    risk_penalty: Decimal
    waste_penalty: Decimal
    partial: bool
    checks_incomplete: bool = False


class Comparison(str, Enum):
    COMPARED = "compared"
    # No scan the week before.
    NO_PREVIOUS_WEEK = "no_previous_week"
    # Only one of the two scores counts the waste (bill unknown for the other).
    NOT_COMPARABLE = "not_comparable"


class ChangeReason(str, Enum):
    FINDINGS_RESOLVED = "findings_resolved"
    NEW_FINDINGS = "new_findings"
    SAVINGS_REALIZED = "savings_realized"
    OTHER = "other"


@dataclass(frozen=True)
class Explained:
    """Score points that dated findings account for, always positive."""

    resolved_risk: Decimal = _ZERO
    realized_waste: Decimal = _ZERO
    new_risk: Decimal = _ZERO
    new_waste: Decimal = _ZERO


def weekly_scores(scores: Iterable[DatedScore]) -> list[DatedScore]:
    """The last score of each week, oldest first. Weeks without a score are absent."""
    kept = {week_of(score.date): score for score in sorted(scores, key=lambda s: s.date)}
    return list(kept.values())


def compare(previous: DatedScore | None, latest: DatedScore) -> Comparison:
    if previous is None or week_of(previous.date) != week_of(latest.date) - _WEEK:
        return Comparison.NO_PREVIOUS_WEEK
    if previous.partial != latest.partial:
        return Comparison.NOT_COMPARABLE
    return Comparison.COMPARED


def main_reason(
    previous: DatedScore, latest: DatedScore, explained: Explained
) -> ChangeReason | None:
    """Why the score moved, or None when it did not."""
    if latest.score == previous.score:
        return None
    risk_move = latest.risk_penalty - previous.risk_penalty
    waste_move = latest.waste_penalty - previous.waste_penalty
    if latest.score > previous.score:
        risk, waste = -risk_move, -waste_move
        by_risk = (risk, explained.resolved_risk, ChangeReason.FINDINGS_RESOLVED)
        by_waste = (waste, explained.realized_waste, ChangeReason.SAVINGS_REALIZED)
    else:
        by_risk = (risk_move, explained.new_risk, ChangeReason.NEW_FINDINGS)
        by_waste = (waste_move, explained.new_waste, ChangeReason.NEW_FINDINGS)
    move, points, reason = by_risk if by_risk[0] >= by_waste[0] else by_waste
    return reason if points > 0 and points * 2 >= move else ChangeReason.OTHER
