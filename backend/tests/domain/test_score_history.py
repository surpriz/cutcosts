"""Weekly points and main reason of a change (V1-02)."""

from datetime import date
from decimal import Decimal

import pytest

from app.domain.score_history import (
    ChangeReason,
    Comparison,
    DatedScore,
    Explained,
    compare,
    main_reason,
    weekly_scores,
)


def dated(
    day: date, score: int = 80, risk: str = "10", waste: str = "10", partial: bool = False
) -> DatedScore:
    return DatedScore(day, score, Decimal(risk), Decimal(waste), partial)


def test_the_last_score_of_each_week_is_kept_and_no_week_is_made_up() -> None:
    monday, sunday = dated(date(2027, 1, 4), 50), dated(date(2027, 1, 10), 60)
    three_weeks_later = dated(date(2027, 1, 27), 70)

    assert weekly_scores([three_weeks_later, sunday, monday]) == [sunday, three_weeks_later]
    assert weekly_scores([]) == []


def test_a_week_across_two_years_is_one_week() -> None:
    december, january = dated(date(2026, 12, 30)), dated(date(2027, 1, 2))

    assert weekly_scores([december, january]) == [january]
    assert compare(january, dated(date(2027, 1, 4))) is Comparison.COMPARED


def test_only_the_week_just_before_is_compared() -> None:
    latest = dated(date(2027, 1, 20))

    assert compare(dated(date(2027, 1, 11)), latest) is Comparison.COMPARED
    assert compare(dated(date(2027, 1, 10)), latest) is Comparison.NO_PREVIOUS_WEEK
    assert compare(None, latest) is Comparison.NO_PREVIOUS_WEEK


@pytest.mark.parametrize("partial", [True, False])
def test_a_partial_score_is_not_compared_with_a_full_one(partial: bool) -> None:
    previous = dated(date(2027, 1, 11), partial=partial)

    assert compare(previous, dated(date(2027, 1, 20), partial=not partial)) is (
        Comparison.NOT_COMPARABLE
    )
    assert compare(previous, dated(date(2027, 1, 20), partial=partial)) is Comparison.COMPARED


@pytest.mark.parametrize(
    ("score", "risk", "waste", "explained", "reason"),
    [
        (90, "0", "10", Explained(resolved_risk=Decimal("10")), ChangeReason.FINDINGS_RESOLVED),
        (90, "10", "0", Explained(realized_waste=Decimal("9")), ChangeReason.SAVINGS_REALIZED),
        (60, "30", "10", Explained(new_risk=Decimal("20")), ChangeReason.NEW_FINDINGS),
        (60, "10", "30", Explained(new_waste=Decimal("20")), ChangeReason.NEW_FINDINGS),
        # Both moved: the bigger move wins.
        (
            87,
            "5",
            "8",
            Explained(resolved_risk=Decimal("5"), realized_waste=Decimal("2")),
            ChangeReason.FINDINGS_RESOLVED,
        ),
        # The bill doubled: one small saving does not get the credit.
        (85, "10", "5", Explained(realized_waste=Decimal("1")), ChangeReason.OTHER),
        # Findings ignored by hand, or an account removed.
        (90, "0", "10", Explained(), ChangeReason.OTHER),
        # New flaws do not explain a rise.
        (90, "0", "10", Explained(new_risk=Decimal("10")), ChangeReason.OTHER),
        (80, "10", "10", Explained(new_risk=Decimal("5"), resolved_risk=Decimal("5")), None),
    ],
)
def test_main_reason(
    score: int, risk: str, waste: str, explained: Explained, reason: ChangeReason | None
) -> None:
    latest = dated(date(2027, 1, 20), score, risk, waste)

    assert main_reason(dated(date(2027, 1, 11)), latest, explained) is reason
