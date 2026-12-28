"""Time from sign-up to the first finding on screen, from stored timestamps (V0-14).

Nothing is estimated: a milestone that was not recorded stays ``None``, and so
does every duration that needs it.
"""

import uuid
from dataclasses import dataclass, fields
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.cloud_account import CloudAccount
from app.models.organization import AuditLog, Member
from app.models.scan import Scan, ScanType
from app.models.user import User
from app.services import audit

# Indicator of the end of V0: first result in under ten minutes.
FIRST_RESULT_TARGET_SECONDS = 600

# What the audit trail records when a customer starts to connect an account.
CONNECTION_STARTED = {
    "aws": audit.ACCOUNT_ROLE_ISSUED,
    "azure": audit.ACCOUNT_CONSENT_REQUESTED,
}


@dataclass(frozen=True)
class FirstResultTimeline:
    """Milestones of one customer, up to the first scan of an account of one cloud."""

    signed_up_at: datetime | None = None
    role_issued_at: datetime | None = None  # Azure: consent asked for
    connected_at: datetime | None = None
    scan_requested_at: datetime | None = None
    scan_started_at: datetime | None = None
    first_finding_at: datetime | None = None
    first_displayed_at: datetime | None = None
    scan_completed_at: datetime | None = None

    def seconds_between(self, start: str, end: str) -> float | None:
        begin, finish = getattr(self, start), getattr(self, end)
        if begin is None or finish is None:
            return None
        return float((finish - begin).total_seconds())

    def steps(self) -> list[tuple[str, str, float | None]]:
        """(from, to, seconds) between consecutive milestones."""
        names = [f.name for f in fields(self)]
        return [(a, b, self.seconds_between(a, b)) for a, b in zip(names, names[1:], strict=False)]


async def _first_audit(
    db: AsyncSession, organization_id: uuid.UUID, action: str, target: str
) -> datetime | None:
    result = await db.execute(
        select(func.min(AuditLog.at)).where(
            AuditLog.organization_id == organization_id,
            AuditLog.action == action,
            AuditLog.target == target,
        )
    )
    return result.scalar_one_or_none()


async def _first_display(
    db: AsyncSession, organization_id: uuid.UUID, since: datetime
) -> datetime | None:
    """First time the API returned at least one finding to a user, after ``since``."""
    rows = await db.execute(
        select(AuditLog.at, AuditLog.details)
        .where(
            AuditLog.organization_id == organization_id,
            AuditLog.action.in_([audit.ACTIONS_LISTED, audit.FINDINGS_LISTED]),
            AuditLog.at >= since,
        )
        .order_by(AuditLog.at)
    )
    return next((at for at, details in rows if (details or {}).get("returned", 0) > 0), None)


async def first_scan(
    db: AsyncSession, organization_id: uuid.UUID, provider: str = "aws"
) -> Scan | None:
    """The oldest scan of any account of the organization on one cloud.

    Not the oldest scan of the oldest account: that one may never have been
    scanned, or its scans may have been deleted.
    """
    return (
        await db.execute(
            select(Scan)
            .join(CloudAccount, CloudAccount.id == Scan.cloud_account_id)
            .where(
                CloudAccount.organization_id == organization_id,
                CloudAccount.provider == provider,
                Scan.scan_type != ScanType.INVENTORY.value,
            )
            .order_by(Scan.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()


async def _first_account(
    db: AsyncSession, organization_id: uuid.UUID, provider: str
) -> uuid.UUID | None:
    return (
        await db.execute(
            select(CloudAccount.id)
            .where(
                CloudAccount.organization_id == organization_id,
                CloudAccount.provider == provider,
            )
            .order_by(CloudAccount.created_at)
            .limit(1)
        )
    ).scalar_one_or_none()


async def first_result_timeline(
    db: AsyncSession, organization_id: uuid.UUID, provider: str = "aws"
) -> FirstResultTimeline:
    signed_up_at = (
        await db.execute(
            select(func.min(User.created_at))
            .join(Member, Member.user_id == User.id)
            .where(Member.organization_id == organization_id)
        )
    ).scalar_one_or_none()

    scan = await first_scan(db, organization_id, provider)
    account_id = (
        scan.cloud_account_id if scan else await _first_account(db, organization_id, provider)
    )
    if account_id is None:
        return FirstResultTimeline(signed_up_at=signed_up_at)
    first_finding_at = scan.first_finding_at if scan else None

    return FirstResultTimeline(
        signed_up_at=signed_up_at,
        role_issued_at=await _first_audit(
            db, organization_id, CONNECTION_STARTED[provider], str(account_id)
        ),
        connected_at=await _first_audit(
            db, organization_id, audit.ACCOUNT_CONNECTED, str(account_id)
        ),
        scan_requested_at=scan.created_at if scan else None,
        scan_started_at=scan.started_at if scan else None,
        first_finding_at=first_finding_at,
        scan_completed_at=scan.completed_at if scan else None,
        first_displayed_at=(
            await _first_display(db, organization_id, first_finding_at)
            if first_finding_at
            else None
        ),
    )
