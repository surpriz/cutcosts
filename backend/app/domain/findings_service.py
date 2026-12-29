"""Lifecycle of a finding: deduplication, automatic resolution, status changes.

Invariants (master plan, section 8.4):
- the same problem on the same resource is ONE finding, refreshed at each scan;
- a finding missing from a complete scan is resolved, and its saving realized;
- "ignored" needs a reason, "snoozed" needs an end date;
- "resolved" is only ever set by a scan, never by hand: we do not pretend.
"""

import hashlib
import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import (
    ACTIVE_FINDING_STATUSES,
    UNASSIGNED_OWNER,
    ActionType,
    Environment,
    FindingCategory,
    FindingStatus,
    Severity,
)
from app.domain.fix_guidance import FixGuidance
from app.domain.money import DEFAULT_DISPLAY_CURRENCY, FxRates, Money, convert
from app.domain.scoring import priority_score, reweigh_priority
from app.models.finding import Finding, Resource, SavingsLedger


class FindingRuleError(ValueError):
    """A finding or a status change breaks an invariant."""


def utcnow() -> datetime:
    """Naive UTC, the convention of every timestamp column in this schema."""
    return datetime.now(UTC).replace(tzinfo=None)


def compute_dedup_key(cloud_account_id: uuid.UUID, control_id: str, resource_pk: uuid.UUID) -> str:
    raw = f"{cloud_account_id}|{control_id}|{resource_pk}"
    return hashlib.sha256(raw.encode()).hexdigest()


@dataclass(frozen=True)
class NormalizedFinding:
    """A finding ready to be stored: resource already resolved to its row."""

    organization_id: uuid.UUID
    cloud_account_id: uuid.UUID
    resource_pk: uuid.UUID
    control_id: str
    action_type: ActionType
    finding_category: FindingCategory
    severity: Severity
    environment: Environment
    owner: str
    monthly_cost: Money
    monthly_saving: Money
    evidence: dict[str, Any]
    fix_guidance: FixGuidance
    client_id: uuid.UUID | None = None
    scan_id: uuid.UUID | None = None
    is_demo: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def validate(self) -> None:
        if not self.evidence:
            raise FindingRuleError(f"{self.control_id}: a finding needs evidence")
        if self.monthly_cost.currency != self.monthly_saving.currency:
            raise FindingRuleError(f"{self.control_id}: cost and saving must share a currency")
        if self.monthly_cost.amount < 0 or self.monthly_saving.amount < 0:
            raise FindingRuleError(f"{self.control_id}: amounts cannot be negative")

    @property
    def dedup_key(self) -> str:
        return compute_dedup_key(self.cloud_account_id, self.control_id, self.resource_pk)


def _priority(item: NormalizedFinding, fx: FxRates) -> Decimal:
    saving_eur = convert(item.monthly_saving, DEFAULT_DISPLAY_CURRENCY, fx).amount
    return priority_score(saving_eur, item.severity, item.environment)


async def upsert_finding(
    db: AsyncSession,
    item: NormalizedFinding,
    fx: FxRates,
    now: datetime | None = None,
) -> Finding:
    """Create the finding, or refresh the existing one with the same dedup key.

    A resolved finding that comes back is reopened. A finding the user
    acknowledged, snoozed or ignored keeps its status.
    Flushes but does not commit.
    """
    item.validate()
    seen_at = now or utcnow()
    priority = _priority(item, fx)

    result = await db.execute(select(Finding).where(Finding.dedup_key == item.dedup_key))
    finding = result.scalar_one_or_none()

    if finding is None:
        finding = Finding(
            id=uuid.uuid4(),
            organization_id=item.organization_id,
            cloud_account_id=item.cloud_account_id,
            resource_id=item.resource_pk,
            control_id=item.control_id,
            dedup_key=item.dedup_key,
            status=FindingStatus.OPEN.value,
            first_seen_at=seen_at,
            is_demo=item.is_demo,
        )
        db.add(finding)
    elif finding.organization_id != item.organization_id:
        # A dedup key embeds the cloud account, so this cannot happen unless
        # an account moved between tenants. Refuse rather than leak.
        raise FindingRuleError("Finding belongs to another organization")
    elif finding.status == FindingStatus.RESOLVED.value:
        finding.status = FindingStatus.OPEN.value
        finding.resolved_at = None
        finding.alerted_at = None

    finding.action_type = item.action_type.value
    finding.finding_category = item.finding_category.value
    finding.severity = item.severity.value
    finding.environment = item.environment.value
    finding.owner = item.owner
    finding.monthly_cost = item.monthly_cost.amount
    finding.monthly_saving = item.monthly_saving.amount
    finding.currency = item.monthly_saving.currency
    finding.priority_score = priority
    finding.evidence = item.evidence
    finding.fix_guidance = item.fix_guidance.model_dump(mode="json")
    finding.last_seen_at = seen_at
    finding.last_scan_id = item.scan_id
    await db.flush()

    await _record_identified_saving(db, finding, item, seen_at)
    return finding


async def _record_identified_saving(
    db: AsyncSession, finding: Finding, item: NormalizedFinding, seen_at: datetime
) -> None:
    result = await db.execute(select(SavingsLedger).where(SavingsLedger.finding_id == finding.id))
    entry = result.scalar_one_or_none()

    if item.monthly_saving.amount <= 0:
        return
    if entry is None:
        db.add(
            SavingsLedger(
                organization_id=finding.organization_id,
                client_id=item.client_id,
                finding_id=finding.id,
                amount=item.monthly_saving.amount,
                currency=item.monthly_saving.currency,
                identified_at=seen_at,
                is_demo=item.is_demo,
            )
        )
    else:
        # The problem is back or its saving changed: it is not realized (anymore).
        entry.amount = item.monthly_saving.amount
        entry.currency = item.monthly_saving.currency
        entry.realized_at = None
    await db.flush()


async def resolve_missing(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID,
    cloud_account_id: uuid.UUID,
    seen_dedup_keys: Collection[str],
    control_ids: Collection[str],
    scan_complete: bool,
    regions: Collection[str] | None = None,
    now: datetime | None = None,
) -> list[Finding]:
    """Resolve the findings a complete scan did not see again.

    Only the controls that actually ran (``control_ids``) are considered, and
    only when the scan finished without error: a partial scan proves nothing.
    ``regions``, when given, limits resolution to resources in those regions:
    a finding in a region the scan did not visit stays as it is.
    """
    if not scan_complete or not control_ids:
        return []
    if regions is not None and not regions:
        return []

    resolved_at = now or utcnow()
    seen = set(seen_dedup_keys)
    query = select(Finding).where(
        Finding.organization_id == organization_id,
        Finding.cloud_account_id == cloud_account_id,
        Finding.control_id.in_(list(control_ids)),
        Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES]),
    )
    if regions is not None:
        query = query.join(Resource, Resource.id == Finding.resource_id).where(
            Resource.region.in_(list(regions))
        )
    result = await db.execute(query)
    resolved: list[Finding] = []
    for finding in result.scalars().all():
        if finding.dedup_key in seen:
            continue
        finding.status = FindingStatus.RESOLVED.value
        finding.resolved_at = resolved_at
        finding.snoozed_until = None
        resolved.append(finding)

    if resolved:
        ledger = await db.execute(
            select(SavingsLedger).where(SavingsLedger.finding_id.in_([f.id for f in resolved]))
        )
        for entry in ledger.scalars().all():
            entry.realized_at = resolved_at
    await db.flush()
    return resolved


_MANUAL_STATUSES = frozenset(
    {
        FindingStatus.OPEN,
        FindingStatus.ACKNOWLEDGED,
        FindingStatus.SNOOZED,
        FindingStatus.IGNORED,
    }
)


async def change_status(
    db: AsyncSession,
    finding: Finding,
    new_status: FindingStatus,
    *,
    reason: str | None = None,
    snoozed_until: datetime | None = None,
    now: datetime | None = None,
) -> Finding:
    """Status change asked by a user. Flushes but does not commit."""
    if new_status not in _MANUAL_STATUSES:
        raise FindingRuleError("A finding is only resolved by a scan that no longer sees it")
    if finding.status == FindingStatus.RESOLVED.value:
        raise FindingRuleError("A resolved finding cannot be changed by hand")

    current = now or utcnow()
    if new_status is FindingStatus.IGNORED:
        if not reason or not reason.strip():
            raise FindingRuleError("A reason is required to ignore a finding")
        finding.ignore_reason = reason.strip()
        finding.snoozed_until = None
    elif new_status is FindingStatus.SNOOZED:
        if snoozed_until is None or snoozed_until <= current:
            raise FindingRuleError("Snoozing needs an end date in the future")
        finding.snoozed_until = snoozed_until
        finding.ignore_reason = None
    else:
        finding.snoozed_until = None
        finding.ignore_reason = None

    finding.status = new_status.value
    await db.flush()
    return finding


async def wake_expired_snoozes(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> list[Finding]:
    """Reopen the snoozed findings whose end date has passed. Flushes.

    Without ``organization_id`` it sweeps every tenant (scheduler only).
    """
    current = now or utcnow()
    statement = select(Finding).where(
        Finding.status == FindingStatus.SNOOZED.value,
        Finding.snoozed_until.is_not(None),
        Finding.snoozed_until <= current,
    )
    if organization_id is not None:
        statement = statement.where(Finding.organization_id == organization_id)
    # The scheduler and an open page may both get here: each finding wakes once.
    result = await db.execute(statement.with_for_update(skip_locked=True))
    woken = list(result.scalars().all())
    for finding in woken:
        finding.status = FindingStatus.OPEN.value
        finding.snoozed_until = None
    await db.flush()
    return woken


MAX_OWNER_LENGTH = 255


def clean_owner(owner: str) -> str:
    """Owner typed by a user: trimmed, single line, never empty."""
    cleaned = " ".join(owner.split())
    if not cleaned:
        raise FindingRuleError("An owner cannot be empty: use 'unassigned'")
    if len(cleaned) > MAX_OWNER_LENGTH:
        raise FindingRuleError(f"An owner is at most {MAX_OWNER_LENGTH} characters")
    return cleaned


@dataclass(frozen=True)
class ResourceCorrection:
    """What changed on a resource, for the audit trail."""

    changes: dict[str, dict[str, str]]
    findings_updated: int


async def correct_resource(
    db: AsyncSession,
    resource: Resource,
    *,
    environment: Environment | None = None,
    owner: str | None = None,
) -> ResourceCorrection:
    """Apply a user correction of environment and/or owner. Flushes.

    The corrected value is locked so later scans keep it, and it is copied to
    every finding of the resource, whose priority follows the new environment.
    """
    changes: dict[str, dict[str, str]] = {}
    # Validate before touching anything: a refused correction changes nothing.
    cleaned_owner = clean_owner(owner) if owner is not None else None

    if environment is not None:
        if environment.value != resource.environment:
            changes["environment"] = {"from": resource.environment, "to": environment.value}
        resource.environment = environment.value
        resource.environment_locked = True
    if cleaned_owner is not None:
        if cleaned_owner != resource.owner:
            changes["owner"] = {"from": resource.owner, "to": cleaned_owner}
        resource.owner = cleaned_owner
        resource.owner_locked = True

    result = await db.execute(
        select(Finding).where(
            Finding.organization_id == resource.organization_id,
            Finding.resource_id == resource.id,
        )
    )
    findings = list(result.scalars().all())
    new_environment = Environment(resource.environment)
    for finding in findings:
        if Environment(finding.environment) is not new_environment:
            finding.priority_score = reweigh_priority(
                finding.priority_score,
                Severity(finding.severity),
                Environment(finding.environment),
                new_environment,
            )
        finding.environment = new_environment.value
        finding.owner = resource.owner or UNASSIGNED_OWNER
    await db.flush()
    return ResourceCorrection(changes=changes, findings_updated=len(findings))
