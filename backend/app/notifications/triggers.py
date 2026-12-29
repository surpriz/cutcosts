"""The events that make a message: found, back from a snooze, new week.

Each one writes to the outbox and sends nothing itself. The ``_safely``
versions never fail their caller: a scan or a page must not break because of an
alert. Free / paid: a free organization gets no alert, and what a scan found
while it was free is not announced later as new.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable
from datetime import datetime

import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.paywall_dependencies import organization_has_finding_details
from app.core.tenancy import scoped
from app.domain.enums import ACTIVE_FINDING_STATUSES, FindingStatus
from app.domain.findings_service import utcnow
from app.models.cloud_account import CloudAccount
from app.models.finding import Finding
from app.models.notification import NotificationRecipient
from app.models.organization import Organization
from app.notifications.content import URGENT
from app.notifications.events import EventType
from app.notifications.outbox import enqueue, purge_old
from app.notifications.routing import Router

logger = structlog.get_logger(__name__)


async def _alerts_allowed(db: AsyncSession, organization: Organization | None) -> bool:
    return (
        organization is not None
        and not organization.is_demo
        and await organization_has_finding_details(db, organization.id)
    )


async def _enqueue_grouped(
    db: AsyncSession,
    organization: Organization,
    event: EventType,
    findings: Iterable[tuple[uuid.UUID, str]],
    now: datetime,
) -> set[uuid.UUID]:
    """One message per recipient, whatever the number of findings.

    ``findings`` are (id, owner) pairs. Returns the members who get a message.
    """
    router = await Router.load(db, organization)
    grouped: dict[uuid.UUID, list[str]] = defaultdict(list)
    recipients: dict[uuid.UUID, NotificationRecipient] = {}
    for finding_id, owner in findings:
        for recipient in router.route(owner, event):
            recipients[recipient.id] = recipient
            grouped[recipient.id].append(str(finding_id))
    for recipient_id, ids in grouped.items():
        await enqueue(db, recipients[recipient_id], event, {"finding_ids": ids}, now)
    return {r.user_id for r in recipients.values() if r.user_id is not None}


async def announce_new_findings(
    db: AsyncSession, account: CloudAccount, now: datetime
) -> set[uuid.UUID]:
    """Critical and high findings of this account not announced yet. Flushes.

    Marking and reading them is one statement: two scans ending together cannot
    announce the same finding. One the user already handled is marked only.
    """
    claimed = await db.execute(
        update(Finding)
        .where(
            Finding.organization_id == account.organization_id,
            Finding.cloud_account_id == account.id,
            Finding.severity.in_(URGENT),
            Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES]),
            Finding.alerted_at.is_(None),
        )
        .values(alerted_at=now)
        .returning(Finding.id, Finding.owner, Finding.status)
    )
    fresh = [(row.id, row.owner) for row in claimed if row.status == FindingStatus.OPEN.value]
    organization = await db.get(Organization, account.organization_id)
    if not fresh or organization is None or not await _alerts_allowed(db, organization):
        return set()
    return await _enqueue_grouped(db, organization, EventType.NEW_FINDINGS, fresh, now)


async def announce_new_findings_safely(db: AsyncSession, account: CloudAccount) -> set[uuid.UUID]:
    """After a scan. Commits. Returns the members who get an alert instead of
    the plain end-of-scan email."""
    try:
        async with db.begin_nested():
            alerted = await announce_new_findings(db, account, utcnow())
        await db.commit()
        return alerted
    except Exception as exc:  # noqa: BLE001 - the scan result stands
        # The findings stay unmarked: the next scan announces them.
        logger.error("notification.new_findings_failed", error_type=type(exc).__name__)
        return set()


async def announce_expired_snoozes(
    db: AsyncSession, woken: Iterable[Finding], now: datetime
) -> None:
    """Snoozed findings that just reopened, of any severity. Flushes."""
    by_organization: dict[uuid.UUID, list[Finding]] = defaultdict(list)
    for finding in woken:
        by_organization[finding.organization_id].append(finding)
    for organization_id, findings in by_organization.items():
        for finding in findings:
            # This message announces it: the next scan must not do it again.
            finding.alerted_at = finding.alerted_at or now
        await db.flush()
        organization = await db.get(Organization, organization_id)
        if organization is not None and await _alerts_allowed(db, organization):
            pairs = [(finding.id, finding.owner) for finding in findings]
            await _enqueue_grouped(db, organization, EventType.SNOOZE_EXPIRED, pairs, now)


async def announce_expired_snoozes_safely(db: AsyncSession, woken: Iterable[Finding]) -> None:
    """The caller commits."""
    findings = list(woken)
    if not findings:
        return
    try:
        async with db.begin_nested():
            await announce_expired_snoozes(db, findings, utcnow())
    except Exception as exc:  # noqa: BLE001 - the page or the sweep goes on
        logger.error("notification.snooze_failed", error_type=type(exc).__name__)


async def _weekly_digest_for(db: AsyncSession, organization: Organization, now: datetime) -> int:
    router = await Router.load(db, organization)
    owners = await db.execute(scoped(select(Finding.owner).distinct(), Finding, organization.id))
    recipients = {r.id: r for r in router.owners(EventType.WEEKLY_DIGEST)}
    for owner in owners.scalars().all():
        recipients.update({r.id: r for r in router.route(owner, EventType.WEEKLY_DIGEST)})
    year, week, _ = now.isocalendar()
    queued = 0
    for recipient in recipients.values():
        queued += await enqueue(
            db, recipient, EventType.WEEKLY_DIGEST, {}, now, dedup_key=f"{year}-W{week:02d}"
        )
    return queued


async def enqueue_weekly_digests(db: AsyncSession, now: datetime) -> int:
    """One summary per recipient and per week, however often it runs. Commits."""
    await purge_old(db, now)
    await db.commit()
    organizations = await db.execute(select(Organization).where(Organization.is_demo.is_(False)))
    queued = 0
    for organization in organizations.scalars().all():
        if not await _alerts_allowed(db, organization):
            continue
        try:
            async with db.begin_nested():
                queued += await _weekly_digest_for(db, organization, now)
            await db.commit()
        except Exception as exc:  # noqa: BLE001 - the other organizations go on
            logger.error("notification.weekly_failed", error_type=type(exc).__name__)
    return queued
