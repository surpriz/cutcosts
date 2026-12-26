"""Priority actions: one ranked list of what to do, cost and risk together (V0-12).

Free / paid: see ``app/schemas/action.py``. Read only; statuses and
corrections go through the findings routes.
"""

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import ColumnElement, func, select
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
from app.domain.enums import ACTIVE_FINDING_STATUSES, RISK_ACTION_TYPES, ActionType, Severity
from app.domain.money import DatedFxRates, Money, UnknownCurrencyError, convert
from app.models.finding import Finding, Resource
from app.models.organization import Organization
from app.schemas.action import (
    ActionOut,
    ActionPage,
    ClosedFlawOut,
    HealthScoreOut,
    TypeSavingOut,
)
from app.services import audit
from app.services.fx_rates import stored_fx_rates
from app.services.health_score import latest_health_score
from app.services.organizations import get_default_client
from app.services.priority_actions import FREE_PREVIEW_ACTIONS, list_priority_actions

router = APIRouter()


@dataclass(frozen=True)
class _Saving:
    resource_type: str
    action_type: str
    findings: int
    amount: Money


def _of_account(cloud_account_id: uuid.UUID | None) -> list[ColumnElement[bool]]:
    return [] if cloud_account_id is None else [Finding.cloud_account_id == cloud_account_id]


async def _open_savings(
    db: AsyncSession, organization_id: uuid.UUID, cloud_account_id: uuid.UUID | None
) -> list[_Saving]:
    """Savings of the active findings, by resource type, kind of action and currency."""
    keys = (Resource.resource_type, Finding.action_type, Finding.currency)
    statement = (
        scoped(
            select(*keys, func.count(), func.sum(Finding.monthly_saving)), Finding, organization_id
        )
        .join(
            Resource,
            (Resource.id == Finding.resource_id)
            & (Resource.organization_id == Finding.organization_id),
        )
        .where(
            Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES]),
            Finding.monthly_saving > 0,
            *_of_account(cloud_account_id),
        )
        .group_by(*keys)
    )
    rows = (await db.execute(statement)).all()
    return [
        _Saving(resource_type, action_type, count, Money(amount, currency))
        for resource_type, action_type, currency, count, amount in rows
    ]


def _by_resource_type(
    savings: list[_Saving], currency: str, fx: DatedFxRates
) -> list[TypeSavingOut]:
    groups: dict[str, list[_Saving]] = {}
    for saving in savings:
        groups.setdefault(saving.resource_type, []).append(saving)
    lines = []
    for resource_type, group in groups.items():
        total = _total([s.amount for s in group], currency, fx)
        lines.append(
            TypeSavingOut(
                resource_type=resource_type,
                findings=sum(s.findings for s in group),
                monthly_saving=total.amount if total else None,
            )
        )
    return sorted(lines, key=lambda x: (-(x.monthly_saving or Decimal("0")), x.resource_type))


async def _flaws_by_severity(
    db: AsyncSession, organization_id: uuid.UUID, cloud_account_id: uuid.UUID | None
) -> dict[str, int]:
    statement = (
        scoped(select(Finding.severity, func.count()), Finding, organization_id)
        .where(
            Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES]),
            Finding.action_type.in_([a.value for a in RISK_ACTION_TYPES]),
            *_of_account(cloud_account_id),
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


async def build_action_page(
    db: AsyncSession,
    organization: Organization,
    *,
    details: bool,
    limit: int,
    offset: int,
    cloud_account_id: uuid.UUID | None = None,
) -> ActionPage:
    """The ranked actions of one organization. Reads only, writes nothing."""
    if not details:
        # No filter on the preview: account by account, it would show more than 3 actions.
        limit, offset, cloud_account_id = FREE_PREVIEW_ACTIONS, 0, None
    actions = await list_priority_actions(db, organization.id, cloud_account_id)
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
                finding=to_finding_out(finding, resource, control, details),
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

    savings = await _open_savings(db, organization.id, cloud_account_id)
    total_saving = _total([s.amount for s in savings], currency, fx)
    total_waste = _total(
        [s.amount for s in savings if s.action_type == ActionType.DELETE.value], currency, fx
    )
    converted = any(s.amount.currency != currency for s in savings)
    client = await get_default_client(db, organization.id)
    score = await latest_health_score(db, client) if client else None

    return ActionPage(
        items=items,
        total=len(actions),
        limit=limit,
        offset=offset,
        redacted=not details,
        hidden=0 if details else len(actions) - len(items),
        health_score=(
            HealthScoreOut(
                score=score.score,
                risk_penalty=score.risk_penalty,
                waste_penalty=score.waste_penalty,
                partial=score.partial,
                checks_incomplete=score.checks_incomplete,
                date=score.date,
            )
            if score
            else None
        ),
        currency=currency,
        total_monthly_saving=total_saving.amount if total_saving else None,
        total_monthly_waste=total_waste.amount if total_waste else None,
        saving_by_resource_type=_by_resource_type(savings, currency, fx),
        flaws_by_severity=await _flaws_by_severity(db, organization.id, cloud_account_id),
        fx_date=fx.as_of if converted else None,
    )


@router.get("", response_model=ActionPage)
async def list_actions(
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
    cloud_account_id: uuid.UUID | None = None,
) -> ActionPage:
    """What to do first, what it brings, and the latest health score.

    The score always covers every account of the organization.
    """
    await wake_snoozes(db, organization.id)
    page = await build_action_page(
        db,
        organization,
        details=paywall.can_view_details,
        limit=limit,
        offset=offset,
        cloud_account_id=cloud_account_id,
    )
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.ACTIONS_LISTED,
        details={
            "cloud_account_id": str(cloud_account_id) if cloud_account_id else None,
            "limit": page.limit,
            "offset": page.offset,
            "returned": len(page.items),
            "redacted": page.redacted,
        },
    )
    await db.commit()
    return page
