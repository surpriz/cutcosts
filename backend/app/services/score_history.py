"""Read side of the health score history (V1-02). Writes nothing.

``health_scores`` keeps one row per day with a scan. The point of a week is
picked when reading, so no row is ever deleted or made up.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import scoped
from app.domain.enums import (
    ACTIVE_FINDING_STATUSES,
    ActionType,
    Environment,
    FindingStatus,
    Severity,
)
from app.domain.money import (
    DEFAULT_DISPLAY_CURRENCY,
    FxRates,
    Money,
    UnknownCurrencyError,
    convert,
)
from app.domain.score_history import (
    HISTORY_WEEKS,
    ChangeReason,
    Comparison,
    DatedScore,
    Explained,
    compare,
    main_reason,
    week_of,
    weekly_scores,
)
from app.domain.scoring import ScoredFinding, risk_penalty, waste_penalty
from app.models.finding import Finding, HealthScore, SavingsLedger
from app.models.organization import ManagedClient
from app.services.health_score import _monthly_bill, _scored_accounts, latest_health_score


@dataclass(frozen=True)
class ScoreChange:
    comparison: Comparison
    previous: DatedScore | None = None
    delta: int | None = None
    reason: ChangeReason | None = None
    findings_resolved: int = 0
    new_findings: int = 0
    # Per month, in the display currency. None when a rate is missing.
    savings_realized: Money | None = None


def dated(row: HealthScore) -> DatedScore:
    return DatedScore(
        date=row.date,
        score=row.score,
        risk_penalty=row.risk_penalty,
        waste_penalty=row.waste_penalty,
        partial=row.partial,
        checks_incomplete=row.checks_incomplete,
    )


async def weekly_history(db: AsyncSession, client: ManagedClient) -> list[DatedScore]:
    """One score per week with a scan, oldest first, over the last 52 weeks."""
    latest = await latest_health_score(db, client)
    if latest is None:
        return []
    since = week_of(latest.date) - timedelta(weeks=HISTORY_WEEKS - 1)
    rows = await db.execute(
        scoped(select(HealthScore), HealthScore, client.organization_id).where(
            HealthScore.client_id == client.id, HealthScore.date >= since
        )
    )
    return weekly_scores(dated(row) for row in rows.scalars().all())


def _day_after(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time.min)


def _risk_points(findings: Sequence[Finding]) -> Decimal:
    return risk_penalty(
        ScoredFinding(ActionType(f.action_type), Severity(f.severity), Environment(f.environment))
        for f in findings
    )


def _total(amounts: Sequence[Money], currency: str, fx: FxRates) -> Money | None:
    total = Money.zero(currency)
    try:
        for amount in amounts:
            total += convert(amount, currency, fx)
    except UnknownCurrencyError:
        return None
    return total


async def latest_change(
    db: AsyncSession,
    client: ManagedClient,
    history: Sequence[DatedScore],
    fx: FxRates,
    currency: str,
) -> ScoreChange | None:
    """The latest score against the week before, and the main reason of the move."""
    if not history:
        return None
    latest = history[-1]
    previous = history[-2] if len(history) > 1 else None
    comparison = compare(previous, latest)
    if previous is None or comparison is not Comparison.COMPARED:
        return ScoreChange(comparison)
    return await explain_change(db, client, previous, latest, fx, currency)


async def explain_change(
    db: AsyncSession,
    client: ManagedClient,
    previous: DatedScore,
    latest: DatedScore,
    fx: FxRates,
    currency: str,
) -> ScoreChange:
    """What happened between two comparable scores, and the main reason of the move."""
    # Scans write findings, then replace the score of the day: what happened on
    # the day of the previous score is already in it.
    start, end = _day_after(previous.date), _day_after(latest.date)
    rows = await db.execute(
        scoped(select(Finding, SavingsLedger), Finding, client.organization_id)
        .outerjoin(
            SavingsLedger,
            (SavingsLedger.finding_id == Finding.id)
            & (SavingsLedger.organization_id == Finding.organization_id)
            & SavingsLedger.realized_at.is_not(None),
        )
        .where(
            Finding.cloud_account_id.in_(_scored_accounts(client)),
            or_(
                (Finding.status == FindingStatus.RESOLVED.value)
                & (Finding.first_seen_at < start)
                & (Finding.resolved_at >= start)
                & (Finding.resolved_at < end),
                Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES])
                & (Finding.first_seen_at >= start)
                & (Finding.first_seen_at < end),
            ),
        )
    )
    resolved: list[Finding] = []
    new: list[Finding] = []
    realized: list[Money] = []
    for finding, saving in rows.tuples().all():
        if finding.status == FindingStatus.RESOLVED.value:
            resolved.append(finding)
            if saving is not None:
                realized.append(Money(saving.amount, saving.currency))
        else:
            new.append(finding)

    async def waste_points(amounts: Sequence[Money]) -> Decimal:
        total = _total(amounts, DEFAULT_DISPLAY_CURRENCY, fx)
        if not total or total.amount <= 0:
            return Decimal("0")
        try:
            at = datetime.combine(latest.date, time.min)
            bill = await _monthly_bill(db, client, fx, at)
        except UnknownCurrencyError:
            return Decimal("0")
        return waste_penalty(total.amount, bill.amount if bill else None)

    explained = Explained(
        resolved_risk=_risk_points(resolved),
        realized_waste=await waste_points(realized),
        new_risk=_risk_points(new),
        new_waste=await waste_points([Money(f.monthly_saving, f.currency) for f in new]),
    )
    displayed = _total(realized, currency, fx)
    return ScoreChange(
        comparison=Comparison.COMPARED,
        previous=previous,
        delta=latest.score - previous.score,
        reason=main_reason(previous, latest, explained),
        findings_resolved=len(resolved),
        new_findings=len(new),
        savings_realized=displayed.rounded() if displayed else None,
    )
