"""Executive reports: list, ask for one, download, email settings (V1-03).

Free / paid: see ``app/schemas/report.py``. Every query is scoped to the
caller's organization. Only the unsubscribe route is public: its signed link
names one membership, and all it does is turn that email off.
"""

import uuid

from fastapi import APIRouter, HTTPException, Request, Response, status
from sqlalchemy import select

from app.api.v1.findings import CurrentOrg, CurrentUser, DbSession, Paywall
from app.core.rate_limit import rate_limit_by_ip
from app.core.tenancy import get_owned_or_404, scoped
from app.domain.enums import MemberRole, ReportStatus
from app.domain.findings_service import utcnow
from app.domain.report import last_closed
from app.models.finding import Report
from app.models.organization import Member, Organization
from app.reports.pdf import file_name
from app.schemas.paywall import PaywallContext
from app.schemas.report import (
    ReportListOut,
    ReportOut,
    ReportRequestIn,
    ReportSettingsIn,
    ReportSettingsOut,
)
from app.services import audit
from app.services.executive_report import (
    NoReportDataError,
    month_scores,
    report_locale,
    request_report,
    unsubscribe,
)
from app.services.organizations import EDITOR_ROLES, get_default_client, get_membership
from app.workers.report_tasks import generate_report

router = APIRouter()


def _require_paid(paywall: PaywallContext) -> None:
    if not paywall.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="The executive report requires a paid plan.",
        )


def _settings(organization: Organization, member: Member | None) -> ReportSettingsOut:
    owner = member is not None and member.role == MemberRole.OWNER.value
    return ReportSettingsOut(
        locale=report_locale(organization),  # type: ignore[arg-type]
        can_change_locale=member is not None and member.role in EDITOR_ROLES,
        monthly_email=member.report_emails if member is not None and owner else None,
    )


@router.get("", response_model=ReportListOut)
async def list_reports(
    db: DbSession, organization: CurrentOrg, user: CurrentUser, paywall: Paywall
) -> ReportListOut:
    """Reports of the organization, most recent first, and the email settings."""
    if not paywall.can_view_details:
        return ReportListOut(
            redacted=True, items=[], settings=None, next_period=None, can_generate=False
        )
    rows = await db.execute(
        scoped(select(Report), Report, organization.id).order_by(
            Report.period.desc(), Report.locale
        )
    )
    month = last_closed(utcnow())
    client = await get_default_client(db, organization.id)
    scored = client is not None and month in await month_scores(db, client, month, months=1)
    return ReportListOut(
        redacted=False,
        items=[ReportOut.model_validate(row) for row in rows.scalars().all()],
        settings=_settings(organization, await get_membership(db, organization.id, user.id)),
        next_period=month.period,
        can_generate=scored,
    )


@router.post("", response_model=ReportOut, status_code=status.HTTP_202_ACCEPTED)
async def create_report(
    body: ReportRequestIn,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> ReportOut:
    """Ask for the report of the last closed month. A worker builds it.

    Asking twice returns the same report.
    """
    _require_paid(paywall)
    client = await get_default_client(db, organization.id)
    try:
        if client is None:
            raise NoReportDataError
        report, build = await request_report(
            db, organization, client, last_closed(utcnow()), body.locale
        )
    except NoReportDataError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No scan was completed last month: there is nothing to report on yet.",
        ) from exc
    if build:
        await audit.record(
            db,
            organization_id=organization.id,
            actor=str(user.id),
            action=audit.REPORT_REQUESTED,
            target=str(report.id),
            details={"period": report.period, "locale": report.locale},
        )
        # Committed first: the worker looks the row up.
        await db.commit()
        generate_report.delay(str(report.id))
    return ReportOut.model_validate(report)


@router.patch("/settings", response_model=ReportSettingsOut)
async def change_settings(
    body: ReportSettingsIn,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> ReportSettingsOut:
    """Language of the report (editors) and monthly email (each owner, for themself)."""
    _require_paid(paywall)
    member = await get_membership(db, organization.id, user.id)
    current = _settings(organization, member)
    if member is None or (body.locale is not None and not current.can_change_locale):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role cannot change the report.")
    if body.monthly_email is not None and current.monthly_email is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only owners get the monthly email.")
    if body.locale is not None:
        organization.locale = body.locale
    if body.monthly_email is not None:
        member.report_emails = body.monthly_email
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.REPORT_SETTINGS_CHANGED,
        details=body.model_dump(exclude_none=True),
    )
    await db.commit()
    return _settings(organization, member)


@router.get("/{report_id}/pdf", response_class=Response)
async def download_report(
    report_id: uuid.UUID,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> Response:
    """The PDF. 404 for a report of another organization, like a missing one."""
    report = await get_owned_or_404(db, Report, report_id, organization.id)
    _require_paid(paywall)
    pdf = await db.scalar(
        scoped(select(Report.pdf), Report, organization.id).where(Report.id == report.id)
    )
    if report.status != ReportStatus.READY.value or pdf is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "This report is not ready yet.")
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.REPORT_DOWNLOADED,
        target=str(report.id),
    )
    name = file_name(report.period, report.locale, report.is_demo)
    await db.commit()
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/unsubscribe", status_code=status.HTTP_204_NO_CONTENT)
@rate_limit_by_ip("30/minute")
async def unsubscribe_from_reports(
    request: Request, response: Response, token: str, db: DbSession
) -> None:
    """Public: called by the link of the email, and by mail clients (RFC 8058)."""
    if not await unsubscribe(db, token):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This link is not valid.")
