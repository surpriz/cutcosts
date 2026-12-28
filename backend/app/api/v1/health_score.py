"""Weekly history of the health score (V1-02).

Free / paid: see ``app/schemas/score_history.py``. Read only.
"""

from fastapi import APIRouter

from app.api.v1.findings import CurrentOrg, DbSession, Paywall
from app.domain.score_history import DatedScore, week_of
from app.schemas.score_history import ScoreChangeOut, ScoreHistoryOut, ScorePointOut
from app.services.fx_rates import stored_fx_rates
from app.services.health_score import latest_health_score
from app.services.organizations import get_default_client
from app.services.score_history import dated, latest_change, weekly_history

router = APIRouter()


def _point(row: DatedScore) -> ScorePointOut:
    return ScorePointOut(
        week=week_of(row.date),
        score=row.score,
        risk_penalty=row.risk_penalty,
        waste_penalty=row.waste_penalty,
        partial=row.partial,
        checks_incomplete=row.checks_incomplete,
        date=row.date,
    )


@router.get("/history", response_model=ScoreHistoryOut)
async def score_history(
    db: DbSession, organization: CurrentOrg, paywall: Paywall
) -> ScoreHistoryOut:
    """The last score of each week, and why it moved since the week before."""
    details = paywall.can_view_details
    client = await get_default_client(db, organization.id)
    if client is None:
        return ScoreHistoryOut(redacted=not details, points=[], change=None)
    if not details:
        latest = await latest_health_score(db, client)
        return ScoreHistoryOut(
            redacted=True, points=[_point(dated(latest))] if latest else [], change=None
        )

    history = await weekly_history(db, client)
    currency = organization.display_currency
    change = await latest_change(db, client, history, await stored_fx_rates(db), currency)
    return ScoreHistoryOut(
        redacted=False,
        points=[_point(row) for row in history],
        change=(
            ScoreChangeOut(
                comparison=change.comparison,
                previous_date=change.previous.date if change.previous else None,
                delta=change.delta,
                reason=change.reason,
                findings_resolved=change.findings_resolved,
                new_findings=change.new_findings,
                savings_realized=(
                    change.savings_realized.amount if change.savings_realized else None
                ),
                currency=currency,
            )
            if change
            else None
        ),
    )
