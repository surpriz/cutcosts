"""Monthly executive report: gather, draw, store and send (V1-03).

One report per client, closed month and language. Once ready, it is never
rebuilt: a document an executive forwarded must not change afterwards.

Demo organizations get a report marked as a demonstration, and no email.
"""

import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

import structlog
from jose import jwt  # type: ignore[import-untyped]
from sqlalchemy import delete, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.paywall_dependencies import organization_has_finding_details
from app.core.security import decode_token
from app.core.tenancy import scoped
from app.domain.actions import ActionableFinding, PriorityAction, build_actions
from app.domain.enums import (
    ACTIVE_FINDING_STATUSES,
    RISK_ACTION_TYPES,
    UNASSIGNED_OWNER,
    ActionType,
    FindingStatus,
    MemberRole,
    ReportStatus,
    Severity,
)
from app.domain.findings_service import utcnow
from app.domain.money import DatedFxRates, FxRates, Money, UnknownCurrencyError, convert
from app.domain.report import (
    REPORT_LOCALES,
    RETENTION_MONTHS,
    SCORE_MONTHS,
    Month,
    MonthScore,
    ReportAction,
    ReportData,
    last_closed,
    pick_actions,
)
from app.domain.score_history import DatedScore
from app.models.cloud_account import CloudAccount
from app.models.finding import Control, Finding, HealthScore, Report, Resource, SavingsLedger
from app.models.organization import ManagedClient, Member, Organization
from app.models.user import User
from app.reports.email import build_email
from app.reports.pdf import render_pdf
from app.services import audit
from app.services.email_service import send_email
from app.services.fx_rates import stored_fx_rates
from app.services.health_score import _scored_accounts
from app.services.organizations import DEFAULT_ORGANIZATION_NAME, get_default_client
from app.services.score_history import dated, explain_change

logger = structlog.get_logger(__name__)

# A report still pending after this long lost its worker: it can be asked again.
PENDING_TIMEOUT = timedelta(minutes=10)
UNSUBSCRIBE_TOKEN = "report_unsubscribe"
_ACTIVE = [s.value for s in ACTIVE_FINDING_STATUSES]
Row = tuple[Finding, Resource, Control]


class NoReportDataError(LookupError):
    """No complete scan during the month: there is nothing to report on."""


def _sum(amounts: Iterable[Money], currency: str, fx: FxRates) -> Money | None:
    total = Money.zero(currency)
    try:
        for amount in amounts:
            total += convert(amount, currency, fx)
    except UnknownCurrencyError:
        return None
    return total


async def month_scores(
    db: AsyncSession, client: ManagedClient, month: Month, months: int = SCORE_MONTHS
) -> dict[Month, DatedScore]:
    """The last score of each month, over the months that end with ``month``."""
    rows = await db.execute(
        scoped(select(HealthScore), HealthScore, client.organization_id)
        .where(
            HealthScore.client_id == client.id,
            HealthScore.date >= month.shift(1 - months).start.date(),
            HealthScore.date < month.end.date(),
        )
        .order_by(HealthScore.date)
    )
    return {Month.of(row.date): dated(row) for row in rows.scalars().all()}


async def _findings_at(db: AsyncSession, client: ManagedClient, at: datetime) -> list[Row]:
    """Findings that were active at the end of the month.

    An ignored finding keeps no date: it is left out, like on the screen.
    """
    rows = await db.execute(
        scoped(select(Finding, Resource, Control), Finding, client.organization_id)
        .join(
            Resource,
            (Resource.id == Finding.resource_id)
            & (Resource.organization_id == Finding.organization_id),
        )
        .join(Control, Control.id == Finding.control_id)
        .where(
            Finding.cloud_account_id.in_(_scored_accounts(client)),
            Finding.first_seen_at < at,
            or_(
                Finding.status.in_(_ACTIVE),
                (Finding.status == FindingStatus.RESOLVED.value) & (Finding.resolved_at >= at),
            ),
        )
    )
    return list(rows.tuples().all())


async def _saved(
    db: AsyncSession, client: ManagedClient, until: datetime, since: datetime | None = None
) -> list[Money]:
    """Savings a scan saw come true. Unlike the public counter, a demo gets its own."""
    statement = (
        scoped(select(SavingsLedger), SavingsLedger, client.organization_id)
        .join(Finding, Finding.id == SavingsLedger.finding_id)
        .where(
            Finding.cloud_account_id.in_(_scored_accounts(client)),
            SavingsLedger.realized_at < until,
        )
    )
    if since is not None:
        statement = statement.where(SavingsLedger.realized_at >= since)
    rows = (await db.execute(statement)).scalars().all()
    return [Money(row.amount, row.currency) for row in rows]


def _resource_label(resource: Resource) -> str:
    """Enough for the technical team to find it, on a line or two.

    Full ARNs and Azure paths repeat the account: only their end is kept.
    """
    identifier = resource.resource_id
    if identifier.startswith("arn:"):
        identifier = identifier.split(":", 5)[-1]
    elif identifier.lower().startswith("/subscriptions/"):
        parts = identifier.split("/")
        group = parts[4] if len(parts) > 5 else None
        identifier = f"{parts[-1]} ({group})" if group else parts[-1]
    if resource.name and resource.name not in identifier:
        return f"{resource.name} ({identifier})"
    return identifier


def _report_action(
    action: PriorityAction, rows: dict[uuid.UUID, Row], currency: str, fx: FxRates
) -> ReportAction:
    finding, resource, control = rows[action.lead.id]
    flaws = [rows[f.id][0] for f in action.closes]
    if action.lead.action_type in RISK_ACTION_TYPES:
        flaws.insert(0, finding)
    return ReportAction(
        control_id=control.id,
        title_en=control.title_en,
        title_fr=control.title_fr,
        saving=_sum([Money(finding.monthly_saving, finding.currency)], currency, fx),
        closes=tuple(Severity(flaw.severity) for flaw in flaws),
        reversible=bool(finding.fix_guidance.get("reversible", True)),
        resource=_resource_label(resource),
        region=resource.region,
        owner=None if finding.owner == UNASSIGNED_OWNER else finding.owner,
    )


async def gather(
    db: AsyncSession,
    organization: Organization,
    client: ManagedClient,
    month: Month,
    fx: DatedFxRates | FxRates,
) -> ReportData:
    """Every figure of the report, as things stood at the end of the month."""
    scores = await month_scores(db, client, month)
    latest = scores.get(month)
    if latest is None:
        raise NoReportDataError(month.period)
    currency = organization.display_currency
    previous = scores.get(month.shift(-1))
    # A score without the bill leaves the waste out: not comparable with a full one.
    change = (
        await explain_change(db, client, previous, latest, fx, currency)
        if previous is not None and previous.partial == latest.partial
        else None
    )

    rows = await _findings_at(db, client, month.end)
    flaws = {severity: 0 for severity in Severity}
    for finding, _, _ in rows:
        if ActionType(finding.action_type) in RISK_ACTION_TYPES:
            flaws[Severity(finding.severity)] += 1

    # Nobody is told to do what was done since.
    by_id = {row[0].id: row for row in rows if row[0].status in _ACTIVE}
    ranked = build_actions(
        ActionableFinding(
            id=finding.id,
            resource_pk=finding.resource_id,
            action_type=ActionType(finding.action_type),
            priority_score=finding.priority_score,
        )
        for finding, _, _ in by_id.values()
    )
    picked = pick_actions(ranked, lambda a: by_id[a.lead.id][0].monthly_saving > 0)

    possible = [Money(f.monthly_saving, f.currency) for f, _, _ in rows if f.monthly_saving > 0]
    saved = await _saved(db, client, month.end)
    converted = any(amount.currency != currency for amount in (*possible, *saved))
    accounts = (
        (
            await db.execute(
                select(CloudAccount.provider).where(CloudAccount.id.in_(_scored_accounts(client)))
            )
        )
        .scalars()
        .all()
    )
    return ReportData(
        month=month,
        organization=(
            None if organization.name == DEFAULT_ORGANIZATION_NAME else organization.name
        ),
        is_demo=organization.is_demo,
        score=latest.score,
        score_partial=latest.partial,
        checks_incomplete=latest.checks_incomplete,
        scores=tuple(
            MonthScore(m, scores[m].score if m in scores else None)
            for m in (month.shift(-i) for i in range(SCORE_MONTHS - 1, -1, -1))
        ),
        delta=change.delta if change else None,
        reason=change.reason if change else None,
        findings_resolved=change.findings_resolved if change else 0,
        new_findings=change.new_findings if change else 0,
        saved_total=_sum(saved, currency, fx),
        saved_in_month=_sum(await _saved(db, client, month.end, month.start), currency, fx),
        still_possible=_sum(possible, currency, fx),
        flaws=flaws,
        actions=tuple(_report_action(action, by_id, currency, fx) for action in picked),
        fx_date=getattr(fx, "as_of", None) if converted else None,
        providers=tuple(sorted(set(accounts))),
        accounts=len(accounts),
        last_scan=latest.date,
    )


def report_locale(organization: Organization) -> str:
    return organization.locale if organization.locale in REPORT_LOCALES else REPORT_LOCALES[0]


async def find_report(
    db: AsyncSession, client: ManagedClient, month: Month, locale: str
) -> Report | None:
    result = await db.execute(
        scoped(select(Report), Report, client.organization_id).where(
            Report.client_id == client.id,
            Report.period == month.period,
            Report.locale == locale,
        )
    )
    report: Report | None = result.scalar_one_or_none()
    return report


async def request_report(
    db: AsyncSession,
    organization: Organization,
    client: ManagedClient,
    month: Month,
    locale: str,
    now: datetime | None = None,
) -> tuple[Report, bool]:
    """The row of a report, and whether a worker has to build it. Flushes.

    Raises:
        NoReportDataError: no score during the month.
    """
    current = now or utcnow()
    if month not in await month_scores(db, client, month, months=1):
        raise NoReportDataError(month.period)
    report = await find_report(db, client, month, locale)
    if report is None:
        report = Report(
            id=uuid.uuid4(),
            organization_id=organization.id,
            client_id=client.id,
            period=month.period,
            locale=locale,
            status=ReportStatus.PENDING.value,
            requested_at=current,
            is_demo=organization.is_demo,
        )
        try:
            async with db.begin_nested():
                db.add(report)
        except IntegrityError:
            # Asked twice at the same moment: the other request has it.
            existing = await find_report(db, client, month, locale)
            if existing is None:
                raise
            return existing, False
        return report, True
    lost = (
        report.status == ReportStatus.PENDING.value
        and report.requested_at < current - PENDING_TIMEOUT
    )
    if report.status == ReportStatus.FAILED.value or lost:
        report.status = ReportStatus.PENDING.value
        report.requested_at = current
        await db.flush()
        return report, True
    return report, False


async def build_report(
    db: AsyncSession, report: Report, fx: DatedFxRates | FxRates, now: datetime | None = None
) -> ReportData:
    """Draw the PDF and store it, unless it is ready already. Flushes."""
    organization = await db.get_one(Organization, report.organization_id)
    client = await db.get_one(ManagedClient, report.client_id)
    data = await gather(db, organization, client, Month.parse(report.period), fx)
    if report.status != ReportStatus.READY.value:
        report.pdf = render_pdf(data, report.locale, (now or utcnow()).date())
        report.status = ReportStatus.READY.value
        await audit.record(
            db,
            organization_id=organization.id,
            actor=audit.REPORT_ACTOR,
            action=audit.REPORT_GENERATED,
            target=str(report.id),
            details={"period": report.period, "locale": report.locale},
        )
    await db.flush()
    return data


# --- monthly email ----------------------------------------------------------


def unsubscribe_token(member_id: uuid.UUID) -> str:
    """Signed, without an end date: a link in an old email must still work.

    It only turns this email off. Its type keeps it from opening a session.
    """
    token: str = jwt.encode(
        {"sub": str(member_id), "type": UNSUBSCRIBE_TOKEN},
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    return token


async def unsubscribe(db: AsyncSession, token: str) -> bool:
    """Turn the monthly email off for the member of a link. Commits."""
    payload: dict[str, Any] | None = decode_token(token)
    if payload is None or payload.get("type") != UNSUBSCRIBE_TOKEN:
        return False
    member = await db.get(Member, uuid.UUID(str(payload["sub"])))
    if member is None:
        return False
    if member.report_emails:
        member.report_emails = False
        await audit.record(
            db,
            organization_id=member.organization_id,
            actor=str(member.user_id),
            action=audit.REPORT_UNSUBSCRIBED,
            target=str(member.id),
        )
        await db.commit()
    return True


async def recipients(db: AsyncSession, organization_id: uuid.UUID) -> list[tuple[Member, User]]:
    """Owners with a verified address who did not opt out."""
    rows = await db.execute(
        scoped(select(Member, User), Member, organization_id)
        .join(User, User.id == Member.user_id)
        .where(
            Member.role == MemberRole.OWNER.value,
            Member.report_emails.is_(True),
            User.is_active.is_(True),
            User.email_verified.is_(True),
        )
        .order_by(Member.created_at)
    )
    return list(rows.tuples().all())


async def email_report(db: AsyncSession, report: Report, data: ReportData) -> int:
    """Send the monthly email once. Commits. Returns the number of emails sent."""
    if report.is_demo or not await organization_has_finding_details(db, report.organization_id):
        return 0
    owners = await recipients(db, report.organization_id)
    if not owners:
        return 0
    # Claimed before sending: two workers on the same report send one email.
    claimed = await db.execute(
        update(Report)
        .where(Report.id == report.id, Report.emailed_at.is_(None))
        .values(emailed_at=utcnow())
        .returning(Report.id)
    )
    if claimed.first() is None:
        return 0
    await db.commit()

    site = settings.FRONTEND_URL.rstrip("/")
    api = (settings.CUTCOSTS_API_URL or site).rstrip("/")
    sent = 0
    for member, user in owners:
        token = unsubscribe_token(member.id)
        message = build_email(
            data,
            report.locale,
            report_url=f"{site}/dashboard/reports",
            unsubscribe_url=f"{site}/unsubscribe?token={token}",
        )
        one_click = f"{api}{settings.API_V1_PREFIX}/reports/unsubscribe?token={token}"
        sent += send_email(
            user.email,
            message.subject,
            message.html,
            message.text,
            headers={
                "List-Unsubscribe": f"<{one_click}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            },
        )
    if sent:
        await audit.record(
            db,
            organization_id=report.organization_id,
            actor=audit.REPORT_ACTOR,
            action=audit.REPORT_EMAILED,
            target=str(report.id),
            details={"recipients": sent},
        )
    else:
        # Nothing left: the next run tries again.
        await db.execute(update(Report).where(Report.id == report.id).values(emailed_at=None))
    await db.commit()
    return sent


async def generate(report_id: uuid.UUID, db: AsyncSession, *, send: bool) -> dict[str, Any]:
    """Work of the task: build one report, then email it when asked. Commits."""
    report = await db.get(Report, report_id)
    if report is None:
        return {"status": "missing"}
    try:
        data = await build_report(db, report, await stored_fx_rates(db))
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - the report must not stay pending
        await db.rollback()
        logger.error("report.failed", report_id=str(report_id), error_type=type(exc).__name__)
        await db.execute(
            update(Report)
            .where(Report.id == report_id, Report.status == ReportStatus.PENDING.value)
            .values(status=ReportStatus.FAILED.value)
        )
        await db.commit()
        return {"status": "failed", "error": type(exc).__name__}
    return {"status": "ready", "emails": await email_report(db, report, data) if send else 0}


async def monthly_reports(db: AsyncSession, now: datetime | None = None) -> list[uuid.UUID]:
    """Reports to build or send for the last closed month. Commits.

    Only for organizations that pay, and never for a demo.
    """
    current = now or utcnow()
    month = last_closed(current)
    organizations = await db.execute(select(Organization).where(Organization.is_demo.is_(False)))
    due: list[uuid.UUID] = []
    for organization in organizations.scalars().all():
        if not await organization_has_finding_details(db, organization.id):
            continue
        client = await get_default_client(db, organization.id)
        if client is None:
            continue
        # One email a month, even when the language changed in between.
        already = await db.execute(
            scoped(select(Report.id), Report, organization.id)
            .where(Report.period == month.period, Report.emailed_at.is_not(None))
            .limit(1)
        )
        if already.first() is not None:
            continue
        try:
            report, build = await request_report(
                db, organization, client, month, report_locale(organization), current
            )
        except NoReportDataError:
            logger.info("report.skipped_no_score", organization_id=str(organization.id))
            continue
        if build or (
            report.status == ReportStatus.READY.value and await recipients(db, organization.id)
        ):
            due.append(report.id)
    await db.commit()
    return due


async def delete_old_reports(db: AsyncSession, now: datetime | None = None) -> int:
    """Delete the reports older than the retention period. Commits."""
    oldest = last_closed(now or utcnow()).shift(1 - RETENTION_MONTHS)
    deleted = await db.execute(
        delete(Report).where(Report.period < oldest.period).returning(Report.id)
    )
    count = len(deleted.all())
    await db.commit()
    return count
