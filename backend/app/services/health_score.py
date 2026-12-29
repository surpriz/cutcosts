"""Health score of a client, stored after each complete scan (V0-12).

The formula and every weight live in ``app/domain/scoring.py``. This module
gathers what the formula needs: the active findings of the client's AWS
and Azure accounts, their savings in euros, and the bills of those same accounts.
"""

import uuid
from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import Select, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import (
    ACTIVE_FINDING_STATUSES,
    ActionType,
    ConnectionStatus,
    Environment,
    Severity,
)
from app.domain.findings_service import utcnow
from app.domain.money import DEFAULT_DISPLAY_CURRENCY, FxRates, Money, convert
from app.domain.scoring import ScoredFinding, health_score
from app.models.cloud_account import CloudAccount
from app.models.cloud_bill import CloudBill
from app.models.finding import Finding, HealthScore
from app.models.organization import ManagedClient
from app.models.scan import Scan, ScanStatus, ScanType
from app.services.cloud_bills import last_closed_month, refresh_bill
from app.services.organizations import get_default_client

logger = structlog.get_logger(__name__)

SCORED_PROVIDERS = ("aws", "azure")
# Start of the note a scan carries for the legacy checks CutCosts never runs on
# purpose. None of them writes a finding: the score lacks nothing.
LEFT_OUT_ON_PURPOSE = "Not checked, because it would need keys or access to your data"


def _scored_accounts(client: ManagedClient) -> Select[tuple[uuid.UUID]]:
    """Accounts behind the score: active and connected at least once.

    Only the clouds whose checks write findings: the bill of another one would
    dilute the waste.
    """
    of_client = CloudAccount.client_id == client.id
    if client.is_default:
        of_client = or_(of_client, CloudAccount.client_id.is_(None))
    return select(CloudAccount.id).where(
        CloudAccount.organization_id == client.organization_id,
        of_client,
        CloudAccount.provider.in_(SCORED_PROVIDERS),
        CloudAccount.is_active.is_(True),
        CloudAccount.connection_status != ConnectionStatus.PENDING.value,
    )


async def _monthly_bill(
    db: AsyncSession, client: ManagedClient, fx: FxRates, now: datetime
) -> Money | None:
    """Sum of the accounts' bills in euros, or None if a single one is unknown.

    Accounts are not scanned at the same minute: in the first days of a month,
    the bill of the month before the last closed one is still accepted.
    """
    oldest = last_closed_month(last_closed_month(now.date()))
    account_ids = set((await db.execute(_scored_accounts(client))).scalars().all())
    result = await db.execute(
        select(CloudBill)
        .where(
            CloudBill.organization_id == client.organization_id,
            CloudBill.cloud_account_id.in_(account_ids),
            CloudBill.month >= oldest,
        )
        .order_by(CloudBill.month)
    )
    latest = {bill.cloud_account_id: bill for bill in result.scalars().all()}
    if not account_ids or set(latest) != account_ids:
        return None
    total = Money.zero(DEFAULT_DISPLAY_CURRENCY)
    for bill in latest.values():
        total += convert(Money(bill.amount, bill.currency), DEFAULT_DISPLAY_CURRENCY, fx)
    return total


async def _some_check_missing(
    db: AsyncSession, client: ManagedClient, being_scanned: uuid.UUID | None
) -> bool:
    """Whether the last finished scan of one of the accounts left a check out.

    ``being_scanned``: its last finished scan is the one before, already outdated.
    """
    rows = await db.execute(
        select(Scan.cloud_account_id, Scan.error_message)
        .where(
            Scan.cloud_account_id.in_(_scored_accounts(client)),
            Scan.status == ScanStatus.COMPLETED.value,
            Scan.scan_type != ScanType.INVENTORY.value,
        )
        .order_by(Scan.created_at)
    )
    latest = dict(rows.tuples().all())  # oldest first: the last one wins
    if being_scanned is not None:
        latest.pop(being_scanned, None)
    return any(m and not m.startswith(LEFT_OUT_ON_PURPOSE) for m in latest.values())


async def store_health_score(
    db: AsyncSession,
    client: ManagedClient,
    fx: FxRates,
    now: datetime | None = None,
    *,
    checks_incomplete: bool = False,
    being_scanned: uuid.UUID | None = None,
) -> HealthScore:
    """Compute the score of the day and create or replace its row. Flushes.

    ``checks_incomplete``: what the caller knows of its own scan. The last scans
    of the client's other accounts count too.
    """
    current = now or utcnow()
    result = await db.execute(
        select(Finding).where(
            Finding.organization_id == client.organization_id,
            Finding.cloud_account_id.in_(_scored_accounts(client)),
            Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES]),
        )
    )
    scored = [
        ScoredFinding(
            action_type=ActionType(finding.action_type),
            severity=Severity(finding.severity),
            environment=Environment(finding.environment),
            monthly_saving_eur=convert(
                Money(finding.monthly_saving, finding.currency), DEFAULT_DISPLAY_CURRENCY, fx
            ).amount,
        )
        for finding in result.scalars().all()
    ]
    bill = await _monthly_bill(db, client, fx, current)
    computed = health_score(scored, bill.amount if bill else None)

    today = current.date()
    existing = await db.execute(
        select(HealthScore).where(HealthScore.client_id == client.id, HealthScore.date == today)
    )
    row = existing.scalar_one_or_none()
    if row is None:
        row = HealthScore(
            id=uuid.uuid4(),
            organization_id=client.organization_id,
            client_id=client.id,
            date=today,
        )
        db.add(row)
    row.score = computed.score
    row.risk_penalty = computed.risk_penalty
    row.waste_penalty = computed.waste_penalty
    row.partial = computed.partial
    row.checks_incomplete = checks_incomplete or await _some_check_missing(
        db, client, being_scanned
    )
    await db.flush()
    return row


async def _client_of(db: AsyncSession, account: CloudAccount) -> ManagedClient | None:
    if account.client_id is not None:
        return await db.get(ManagedClient, account.client_id)
    return await get_default_client(db, account.organization_id)


async def refresh_health_score_safely(
    db: AsyncSession,
    *,
    account: CloudAccount,
    session: Any,
    fx: FxRates,
    scan_complete: bool,
    scan_usable: bool = True,
    scan_running: bool = False,
    now: datetime | None = None,
) -> HealthScore | None:
    """Read the bill, store the score, commit. Never breaks the scan.

    One refused check must not freeze the score: it is stored and flagged. A scan
    that is not usable (no check ran) proves nothing: the previous score stays.
    ``scan_running``: called before the scan is marked finished.
    """
    if not scan_usable:
        logger.info("health_score.skipped_unusable_scan", cloud_account_id=str(account.id))
        return None
    try:
        async with db.begin_nested():
            await refresh_bill(db, account, session, now)
            client = await _client_of(db, account)
            row = (
                await store_health_score(
                    db,
                    client,
                    fx,
                    now,
                    checks_incomplete=not scan_complete,
                    being_scanned=account.id if scan_running else None,
                )
                if client
                else None
            )
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - the scan result must stand
        logger.error(
            "health_score.failed",
            cloud_account_id=str(account.id),
            error_type=type(exc).__name__,
        )
        return None
    if row is not None:
        logger.info("health_score.stored", score=row.score, partial=row.partial)
    return row


async def latest_health_score(db: AsyncSession, client: ManagedClient) -> HealthScore | None:
    result = await db.execute(
        select(HealthScore)
        .where(
            HealthScore.organization_id == client.organization_id,
            HealthScore.client_id == client.id,
        )
        .order_by(HealthScore.date.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
