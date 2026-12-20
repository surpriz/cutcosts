"""Turn what controls report into stored resources and findings."""

from collections.abc import Iterable, Sequence
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine.base import Check, CheckContext, ControlSpec, FindingDraft, ResourceRef
from app.domain.enums import Environment
from app.domain.environment import infer_environment, infer_owner
from app.domain.findings_service import NormalizedFinding, upsert_finding, utcnow
from app.domain.money import FxRates
from app.models.finding import Control, Finding, Resource


async def sync_controls(db: AsyncSession, checks: Iterable[Check]) -> None:
    """Make the ``controls`` table match the registered controls. Flushes."""
    await sync_control_specs(db, (check.spec for check in checks))


async def sync_control_specs(db: AsyncSession, specs: Iterable[ControlSpec]) -> None:
    """Same as ``sync_controls``, for controls fed by legacy scanners. Flushes."""
    for spec in specs:
        control = await db.get(Control, spec.id)
        if control is None:
            control = Control(id=spec.id)
            db.add(control)
        control.provider = spec.provider
        control.title_en = spec.title_en
        control.title_fr = spec.title_fr
        control.source = spec.source.value
        control.action_type = spec.action_type.value
        control.finding_category = spec.finding_category.value
        control.default_severity = spec.default_severity.value
        control.mappings = spec.mappings or None
        control.is_active = True
    await db.flush()


async def _upsert_resource(
    db: AsyncSession,
    context: CheckContext,
    ref: ResourceRef,
    draft: FindingDraft,
    seen_at: datetime,
) -> Resource:
    result = await db.execute(
        select(Resource).where(
            Resource.cloud_account_id == context.cloud_account_id,
            Resource.resource_type == ref.resource_type,
            Resource.resource_id == ref.resource_id,
        )
    )
    resource = result.scalar_one_or_none()
    if resource is None:
        resource = Resource(
            organization_id=context.organization_id,
            cloud_account_id=context.cloud_account_id,
            resource_id=ref.resource_id,
            resource_type=ref.resource_type,
            first_seen_at=seen_at,
            environment=Environment.UNKNOWN.value,
            environment_locked=False,
            owner_locked=False,
        )
        db.add(resource)

    resource.name = ref.name
    resource.region = ref.region
    resource.tags = ref.tags
    resource.cost_monthly = draft.monthly_cost.amount
    resource.currency = draft.monthly_cost.currency
    resource.last_activity_at = ref.last_activity_at
    resource.managed_by_iac = ref.managed_by_iac
    resource.last_seen_at = seen_at

    # A value corrected by the user wins over anything deduced from tags.
    if not resource.environment_locked:
        deduced = draft.environment or infer_environment(ref.tags, context.account_name, ref.name)
        resource.environment = deduced.value
    if not resource.owner_locked:
        resource.owner = draft.owner or infer_owner(ref.tags)

    await db.flush()
    return resource


async def persist_drafts(
    db: AsyncSession,
    context: CheckContext,
    spec: ControlSpec,
    drafts: Sequence[FindingDraft],
    fx: FxRates,
    now: datetime | None = None,
) -> list[Finding]:
    """Store the drafts of one control run. Flushes but does not commit.

    Returns the stored findings; their dedup keys feed ``resolve_missing``.
    """
    seen_at = now or utcnow()
    stored: list[Finding] = []
    for draft in drafts:
        resource = await _upsert_resource(db, context, draft.resource, draft, seen_at)
        finding = await upsert_finding(
            db,
            NormalizedFinding(
                organization_id=context.organization_id,
                cloud_account_id=context.cloud_account_id,
                resource_pk=resource.id,
                control_id=spec.id,
                action_type=spec.action_type,
                finding_category=spec.finding_category,
                severity=draft.severity or spec.default_severity,
                environment=Environment(resource.environment),
                owner=resource.owner,
                monthly_cost=draft.monthly_cost,
                monthly_saving=draft.monthly_saving,
                evidence=draft.evidence,
                fix_guidance=draft.fix_guidance,
                client_id=context.client_id,
                scan_id=context.scan_id,
                is_demo=context.is_demo,
            ),
            fx,
            now=seen_at,
        )
        stored.append(finding)
    return stored
