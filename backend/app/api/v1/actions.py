"""Priority actions: one ranked list of what to do, cost and risk together (V0-12).

Free / paid: see ``app/schemas/action.py``. Read only; statuses and
corrections go through the findings routes.
"""

import uuid
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.findings import (
    CurrentOrg,
    CurrentUser,
    DbSession,
    Paywall,
    finding_rows,
    to_finding_out,
    wake_snoozes,
)
from app.core.tenancy import scoped
from app.domain.enums import ACTIVE_FINDING_STATUSES, RISK_ACTION_TYPES, Severity
from app.domain.money import DatedFxRates, Money, UnknownCurrencyError, convert
from app.models.finding import Finding
from app.schemas.action import ActionOut, ActionPage, ClosedFlawOut, HealthScoreOut
from app.services import audit
from app.services.fx_rates import stored_fx_rates
from app.services.health_score import latest_health_score
from app.services.organizations import get_default_client
from app.services.priority_actions import FREE_PREVIEW_ACTIONS, list_priority_actions

router = APIRouter()


async def _savings_by_currency(db: AsyncSession, organization_id: uuid.UUID) -> list[Money]:
    statement = (
        scoped(select(Finding.currency, func.sum(Finding.monthly_saving)), Finding, organization_id)
        .where(
            Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES]),
            Finding.is_demo.is_(False),
        )
        .group_by(Finding.currency)
    )
    rows = (await db.execute(statement)).all()
    return [Money(amount or Decimal("0"), currency) for currency, amount in rows]


async def _flaws_by_severity(db: AsyncSession, organization_id: uuid.UUID) -> dict[str, int]:
    statement = (
        scoped(select(Finding.severity, func.count()), Finding, organization_id)
        .where(
            Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES]),
            Finding.action_type.in_([a.value for a in RISK_ACTION_TYPES]),
            Finding.is_demo.is_(False),
        )
        .group_by(Finding.severity)
    )
    counts = {row[0]: row[1] for row in (await db.execute(statement)).all()}
    return {severity.value: counts.get(severity.value, 0) for severity in Severity}


def _total(savings: list[Money], currency: str, fx: DatedFxRates) -> Money | None:
    total = Money.zero(currency)
    try:
        for saving in savings:
            total += convert(saving, currency, fx)
    except UnknownCurrencyError:
        return None
    return total.rounded()


def _displayed(saving: Money, currency: str, fx: DatedFxRates) -> Money:
    try:
        return convert(saving, currency, fx).rounded()
    except UnknownCurrencyError:
        return saving.rounded()


@router.get("", response_model=ActionPage)
async def list_actions(
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ActionPage:
    """What to do first, what it brings, and the latest health score."""
    await wake_snoozes(db, organization.id)
    actions = await list_priority_actions(db, organization.id)
    if not paywall.is_paid:
        limit, offset = FREE_PREVIEW_ACTIONS, 0
    page = actions[offset : offset + limit]

    ids = [finding.id for action in page for finding in (action.lead, *action.closes)]
    rows = {
        finding.id: (finding, resource, control)
        for finding, resource, control in (
            await db.execute(finding_rows(organization.id).where(Finding.id.in_(ids)))
        ).all()
    }

    fx = await stored_fx_rates(db)
    currency = organization.display_currency
    items: list[ActionOut] = []
    for action in page:
        finding, resource, control = rows[action.lead.id]
        saving = _displayed(Money(finding.monthly_saving, finding.currency), currency, fx)
        flaws = [rows[flaw.id] for flaw in action.closes]
        items.append(
            ActionOut(
                finding=to_finding_out(finding, resource, control, paywall.is_paid),
                closes=[
                    ClosedFlawOut(
                        control_id=flaw.control_id,
                        title_en=flaw_control.title_en,
                        title_fr=flaw_control.title_fr,
                        severity=flaw.severity,
                    )
                    for flaw, _, flaw_control in flaws
                ],
                monthly_saving=saving.amount,
                currency=saving.currency,
                priority_score=action.priority_score,
            )
        )

    savings = await _savings_by_currency(db, organization.id)
    total_saving = _total(savings, currency, fx)
    converted = any(s.currency != currency and s.amount > 0 for s in savings)
    client = await get_default_client(db, organization.id)
    score = await latest_health_score(db, client) if client else None

    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.ACTIONS_LISTED,
        details={
            "limit": limit,
            "offset": offset,
            "returned": len(items),
            "redacted": not paywall.is_paid,
        },
    )
    await db.commit()

    return ActionPage(
        items=items,
        total=len(actions),
        limit=limit,
        offset=offset,
        redacted=not paywall.is_paid,
        hidden=0 if paywall.is_paid else len(actions) - len(items),
        health_score=(
            HealthScoreOut(
                score=score.score,
                risk_penalty=score.risk_penalty,
                waste_penalty=score.waste_penalty,
                partial=score.partial,
                date=score.date,
            )
            if score
            else None
        ),
        currency=currency,
        total_monthly_saving=total_saving.amount if total_saving else None,
        flaws_by_severity=await _flaws_by_severity(db, organization.id),
        fx_date=fx.as_of if converted else None,
    )
