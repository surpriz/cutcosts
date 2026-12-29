"""Unified findings: list, status changes, environment and owner corrections.

V0-09, V0-10 and V0-13. Every query is scoped to the caller's organization and every
call leaves an audit entry.

Free / paid (see ``app/schemas/finding.py``):
- ``GET /findings``: free accounts get ``FindingPreview`` rows, and the list
  stops at the 3 previewed actions;
- ``GET /findings/{id}``: same preview for those 3, 402 for any other;
- ``PATCH /findings/{id}/status`` and ``PATCH /assets/{id}``: paid only (403),
  since a free account cannot see which resource it would act on.
Viewers can read but not change anything.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_current_org
from app.core.database import get_db
from app.core.paywall_dependencies import get_paywall_context
from app.core.tenancy import get_owned_or_404, scoped
from app.domain.enums import ActionType, Environment, FindingStatus
from app.domain.findings_service import (
    FindingRuleError,
    change_status,
    correct_resource,
    wake_expired_snoozes,
)
from app.models.finding import Control, Finding, Resource
from app.models.organization import Organization
from app.models.user import User
from app.notifications.triggers import announce_expired_snoozes_safely
from app.schemas.finding import (
    FindingOut,
    FindingPage,
    FindingPreview,
    ResourceCorrectionIn,
    ResourceOut,
    StatusChange,
)
from app.schemas.paywall import PaywallContext
from app.services import audit
from app.services.organizations import EDITOR_ROLES, get_membership
from app.services.priority_actions import FREE_PREVIEW_ACTIONS, free_preview_finding_ids

router = APIRouter()
assets_router = APIRouter()

DbSession = Annotated[AsyncSession, Depends(get_db)]
CurrentOrg = Annotated[Organization, Depends(get_current_org)]
CurrentUser = Annotated[User, Depends(get_current_active_user)]
Paywall = Annotated[PaywallContext, Depends(get_paywall_context)]


async def _require_editor(
    db: AsyncSession, organization: Organization, user: User, paywall: PaywallContext
) -> None:
    if not paywall.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Changing findings requires a paid plan.",
        )
    member = await get_membership(db, organization.id, user.id)
    if member is None or member.role not in EDITOR_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your role cannot change findings.",
        )


def to_finding_out(
    finding: Finding, resource: Resource, control: Control, details: bool
) -> FindingOut | FindingPreview:
    """The finding as the plan allows it: every field, or the free preview."""
    common = {
        "id": finding.id,
        "cloud_account_id": finding.cloud_account_id,
        "provider": control.provider,
        "resource_type": resource.resource_type,
        "control_id": finding.control_id,
        "title_en": control.title_en,
        "title_fr": control.title_fr,
        "action_type": finding.action_type,
        "finding_category": finding.finding_category,
        "severity": finding.severity,
        "environment": finding.environment,
        "status": finding.status,
        "snoozed_until": finding.snoozed_until,
        "monthly_saving": finding.monthly_saving,
        "currency": finding.currency,
        "priority_score": finding.priority_score,
        "first_seen_at": finding.first_seen_at,
        "last_seen_at": finding.last_seen_at,
        "resolved_at": finding.resolved_at,
    }
    if not details:
        return FindingPreview.model_validate(common)
    return FindingOut.model_validate(
        {
            **common,
            "resource_pk": resource.id,
            "environment_locked": resource.environment_locked,
            "ignore_reason": finding.ignore_reason,
            "resource_identifier": resource.resource_id,
            "resource_name": resource.name,
            "region": resource.region,
            "owner": finding.owner,
            "owner_locked": resource.owner_locked,
            "monthly_cost": finding.monthly_cost,
            "evidence": finding.evidence,
            "fix_guidance": finding.fix_guidance,
        }
    )


def finding_rows(organization_id: uuid.UUID) -> Select[tuple[Finding, Resource, Control]]:
    statement = (
        select(Finding, Resource, Control)
        .join(
            Resource,
            (Resource.id == Finding.resource_id)
            & (Resource.organization_id == Finding.organization_id),
        )
        .join(Control, Control.id == Finding.control_id)
    )
    return scoped(statement, Finding, organization_id)


async def _load_one(
    db: AsyncSession, finding_id: uuid.UUID, organization_id: uuid.UUID
) -> tuple[Finding, Resource, Control]:
    result = await db.execute(finding_rows(organization_id).where(Finding.id == finding_id))
    row = result.one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    finding, resource, control = row
    return finding, resource, control


async def wake_snoozes(db: AsyncSession, organization_id: uuid.UUID) -> None:
    """Reopen the snoozes that ran out before anyone looks at a list.

    A late scheduler must never hide a finding.
    """
    woken = await wake_expired_snoozes(db, organization_id=organization_id)
    for finding in woken:
        await audit.record(
            db,
            organization_id=organization_id,
            actor=audit.SCHEDULER_ACTOR,
            action=audit.FINDING_SNOOZE_EXPIRED,
            target=str(finding.id),
        )
    await announce_expired_snoozes_safely(db, woken)


@router.get("", response_model=FindingPage)
@router.get("/", response_model=FindingPage, include_in_schema=False)
async def list_findings(
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
    status_filter: Annotated[list[FindingStatus] | None, Query(alias="status")] = None,
    action_type: ActionType | None = None,
    environment: Environment | None = None,
    cloud_account_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FindingPage:
    """Findings of the organization, highest priority first."""
    await wake_snoozes(db, organization.id)

    statement = finding_rows(organization.id)
    if status_filter:
        statement = statement.where(Finding.status.in_([s.value for s in status_filter]))
    if action_type is not None:
        statement = statement.where(Finding.action_type == action_type.value)
    if environment is not None:
        statement = statement.where(Finding.environment == environment.value)
    if cloud_account_id is not None:
        statement = statement.where(Finding.cloud_account_id == cloud_account_id)

    if not paywall.can_view_details:
        # Same preview as the priority actions, whatever the filters: the rest
        # never leaves the API. ``total`` still counts everything.
        limit, offset = FREE_PREVIEW_ACTIONS, 0

    total = (await db.execute(select(func.count()).select_from(statement.subquery()))).scalar_one()
    if not paywall.can_view_details:
        preview = await free_preview_finding_ids(db, organization.id)
        statement = statement.where(Finding.id.in_(preview))
    rows = (
        await db.execute(
            statement.order_by(Finding.priority_score.desc(), Finding.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()

    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.FINDINGS_LISTED,
        details={
            "status": [s.value for s in status_filter] if status_filter else None,
            "action_type": action_type.value if action_type else None,
            "environment": environment.value if environment else None,
            "cloud_account_id": str(cloud_account_id) if cloud_account_id else None,
            "limit": limit,
            "offset": offset,
            "returned": len(rows),
            "redacted": not paywall.can_view_details,
        },
    )
    await db.commit()

    return FindingPage(
        items=[to_finding_out(f, r, c, paywall.can_view_details) for f, r, c in rows],
        total=total,
        limit=limit,
        offset=offset,
        redacted=not paywall.can_view_details,
    )


@router.get("/{finding_id}", response_model=FindingOut | FindingPreview)
async def get_finding(
    finding_id: uuid.UUID,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> FindingOut | FindingPreview:
    # Same 404 for a foreign id as for a missing one, before the plan is checked.
    finding, resource, control = await _load_one(db, finding_id, organization.id)
    if not paywall.can_view_details and finding.id not in await free_preview_finding_ids(
        db, organization.id
    ):
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="This finding is included in paid plans.",
        )
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.FINDING_VIEWED,
        target=str(finding.id),
        details={"redacted": not paywall.can_view_details},
    )
    await db.commit()
    return to_finding_out(finding, resource, control, paywall.can_view_details)


@router.patch("/{finding_id}/status", response_model=FindingOut)
async def update_finding_status(
    finding_id: uuid.UUID,
    payload: StatusChange,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> FindingOut | FindingPreview:
    """Acknowledge, snooze, ignore or reopen a finding. Never resolve it."""
    # Same 404 for a foreign id as for a missing one, before any other check.
    finding, resource, control = await _load_one(db, finding_id, organization.id)
    await _require_editor(db, organization, user, paywall)

    previous = finding.status
    try:
        await change_status(
            db,
            finding,
            payload.status,
            reason=payload.reason,
            snoozed_until=payload.snoozed_until,
        )
    except FindingRuleError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.FINDING_STATUS_CHANGED,
        target=str(finding.id),
        details={
            "from": previous,
            "to": finding.status,
            "reason": finding.ignore_reason,
            "snoozed_until": finding.snoozed_until.isoformat() if finding.snoozed_until else None,
        },
    )
    await db.commit()
    return to_finding_out(finding, resource, control, paywall.can_view_details)


@assets_router.patch("/{resource_pk}", response_model=ResourceOut)
async def correct_asset(
    resource_pk: uuid.UUID,
    payload: ResourceCorrectionIn,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> ResourceOut:
    """Correct the environment and/or owner of a resource.

    The value is locked: later scans keep it instead of the one deduced from
    tags. Every finding of the resource follows.
    """
    resource = await get_owned_or_404(db, Resource, resource_pk, organization.id)
    await _require_editor(db, organization, user, paywall)

    try:
        correction = await correct_resource(
            db, resource, environment=payload.environment, owner=payload.owner
        )
    except FindingRuleError as exc:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.RESOURCE_CORRECTED,
        target=str(resource.id),
        details={
            "changes": correction.changes,
            "findings_updated": correction.findings_updated,
        },
    )
    await db.commit()
    return ResourceOut(
        id=resource.id,
        resource_type=resource.resource_type,
        environment=resource.environment,
        environment_locked=resource.environment_locked,
        owner=resource.owner,
        owner_locked=resource.owner_locked,
        findings_updated=correction.findings_updated,
    )
