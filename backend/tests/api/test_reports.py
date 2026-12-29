"""Executive reports (V1-03): figures, isolation, monthly email, opting out."""

from contextlib import asynccontextmanager
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest.mock import MagicMock

import pytest
from httpx import AsyncClient
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import persist_drafts
from app.core.config import settings
from app.core.security import create_access_token
from app.domain.enums import MemberRole
from app.domain.findings_service import resolve_missing
from app.domain.report import Month
from app.models.finding import Finding, HealthScore, Report
from app.models.fx_rate import FxRate
from app.models.organization import AuditLog, Member
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.services import executive_report
from app.services.executive_report import gather, unsubscribe_token
from app.workers import report_tasks, tasks
from app.workers.celery_app import celery_app
from tests.factories import (
    FX,
    IDLE_VOLUME,
    PUBLIC_BUCKET,
    Tenant,
    add_controls,
    make_tenant,
    tenant_for,
    volume_draft,
)

URL = "/api/v1/reports"
NOW = datetime(2027, 1, 1, 7)
DECEMBER = Month(2026, 12)
PROD = {"Environment": "prod"}


@pytest.fixture(autouse=True)
def first_of_january(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in ("app.services.executive_report", "app.api.v1.reports"):
        monkeypatch.setattr(f"{module}.utcnow", lambda: NOW)


@pytest.fixture
def queued(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    delay = MagicMock()
    monkeypatch.setattr(report_tasks.generate_report, "delay", delay)
    return delay


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    send = MagicMock(return_value=True)
    monkeypatch.setattr(executive_report, "send_email", send)
    return send


def score_row(tenant: Tenant, day: date, score: int, partial: bool = False) -> HealthScore:
    return HealthScore(
        organization_id=tenant.organization.id,
        client_id=tenant.client.id,
        date=day,
        score=score,
        risk_penalty=Decimal(100 - score),
        waste_penalty=Decimal("0"),
        partial=partial,
    )


async def fill(db: AsyncSession, tenant: Tenant, prefix: str) -> None:
    """Two months: a volume removed in December, one left, four public buckets."""
    tenant.account.connection_status = "connected"
    await add_controls(db, IDLE_VOLUME, PUBLIC_BUCKET)
    if (await db.execute(select(FxRate.currency))).first() is None:
        db.add(
            FxRate(
                rate_date=date(2026, 12, 31),
                currency="USD",
                units_per_eur=Decimal("1.25"),
                fetched_at=NOW,
            )
        )
    november = datetime(2026, 11, 10)
    context = tenant.context()
    gone, left = [
        (
            await persist_drafts(
                db, context, IDLE_VOLUME, [volume_draft(f"{prefix}-{n}", s, PROD)], FX, november
            )
        )[0]
        for n, s in (("gone", "125"), ("left", "50"))
    ]
    buckets = [volume_draft(f"{prefix}-bucket-{n}", "0", PROD) for n in range(4)]
    await persist_drafts(db, context, PUBLIC_BUCKET, buckets, FX, november)
    # Found after the month: not in the December report.
    await persist_drafts(
        db, context, PUBLIC_BUCKET, [volume_draft(f"{prefix}-late", "0", PROD)], FX, NOW
    )
    await resolve_missing(
        db,
        organization_id=tenant.organization.id,
        cloud_account_id=tenant.account.id,
        seen_dedup_keys={left.dedup_key},
        control_ids=[IDLE_VOLUME.id],
        scan_complete=True,
        now=datetime(2026, 12, 20),
    )
    db.add_all(
        [
            score_row(tenant, date(2026, 11, 30), 50),
            score_row(tenant, date(2026, 12, 5), 1),
            score_row(tenant, date(2026, 12, 28), 58),
            score_row(tenant, date(2027, 1, 1), 99),
        ]
    )
    await db.commit()


@pytest.fixture
async def mine(db_session: AsyncSession, test_user: User) -> Tenant:
    tenant = await tenant_for(db_session, test_user)
    await fill(db_session, tenant, "vol-mine")
    return tenant


async def pay(db: AsyncSession, user: User, plan: SubscriptionPlan) -> None:
    db.add(UserSubscription(user_id=user.id, plan_id=plan.id, status="active"))
    await db.commit()


async def run_task(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, report_id: Any, send: bool = False
) -> dict[str, Any]:
    @asynccontextmanager
    async def session() -> Any:
        yield db

    monkeypatch.setattr(tasks, "AsyncSessionLocal", session)
    return await report_tasks._generate_report(report_id, send)


def pdf_text(content: bytes) -> str:
    return "".join(p.extract_text() for p in PdfReader(BytesIO(content)).pages)


# --- figures ----------------------------------------------------------------


async def test_figures_stand_at_the_end_of_the_month(
    db_session: AsyncSession, mine: Tenant
) -> None:
    data = await gather(db_session, mine.organization, mine.client, DECEMBER, FX)

    assert (data.score, data.delta) == (58, 8)
    assert [point.score for point in data.scores] == [None, None, None, None, 50, 58]
    assert data.saved_total is not None and data.saved_in_month is not None
    assert data.still_possible is not None
    # 125 and 50 dollars at 1.25 dollar per euro.
    assert (data.saved_total.amount, data.saved_in_month.amount) == (100, 100)
    assert (data.still_possible.amount, data.still_possible.currency) == (40, "EUR")
    assert {s.value: n for s, n in data.flaws.items()} == {
        "critical": 4,
        "high": 0,
        "medium": 0,
        "low": 0,
    }
    # Four critical flaws rank first: the last action still brings money.
    assert [a.control_id for a in data.actions] == ["AWS-01", "AWS-01", "AWS-14"]


async def test_scores_with_and_without_the_bill_are_not_compared(
    db_session: AsyncSession, mine: Tenant
) -> None:
    november = await db_session.scalar(
        select(HealthScore).where(HealthScore.date == date(2026, 11, 30))
    )
    assert november is not None
    november.partial = True
    await db_session.flush()
    data = await gather(db_session, mine.organization, mine.client, DECEMBER, FX)
    assert (data.delta, data.reason) == (None, None)


async def test_what_was_fixed_since_is_no_longer_an_action(
    db_session: AsyncSession, mine: Tenant
) -> None:
    left = await db_session.scalar(
        select(Finding).where(Finding.control_id == "AWS-14", Finding.status == "open")
    )
    assert left is not None
    left.status, left.resolved_at = "resolved", datetime(2027, 1, 1, 3)
    await db_session.flush()
    data = await gather(db_session, mine.organization, mine.client, DECEMBER, FX)
    assert data.still_possible is not None and data.still_possible.amount == 40
    assert [a.control_id for a in data.actions] == ["AWS-01"] * 3


# --- API --------------------------------------------------------------------


async def test_ask_build_download(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    mine: Tenant,
    queued: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = paid_authenticated_async_client
    first = await client.post(URL, json={"locale": "fr"})
    again = await client.post(URL, json={"locale": "fr"})

    assert (first.status_code, first.json()["status"]) == (202, "pending")
    assert again.json()["id"] == first.json()["id"]
    queued.assert_called_once_with(first.json()["id"])
    pdf_url = f"{URL}/{first.json()['id']}/pdf"
    assert (await client.get(pdf_url)).status_code == 409

    report = (await db_session.execute(select(Report))).scalar_one()
    assert await run_task(db_session, monkeypatch, report.id) == {"status": "ready", "emails": 0}
    download = await client.get(pdf_url)

    assert download.status_code == 200
    assert download.headers["content-type"] == "application/pdf"
    assert "cutcosts-rapport-2026-12.pdf" in download.headers["content-disposition"]
    assert download.headers["cache-control"] == "private, no-store"
    text = pdf_text(download.content)
    assert "vol-mine-left" in text and "vol-mine-late" not in text
    listed = (await client.get(URL)).json()
    assert [(r["period"], r["locale"], r["status"]) for r in listed["items"]] == [
        ("2026-12", "fr", "ready")
    ]
    assert (listed["next_period"], listed["can_generate"]) == ("2026-12", True)
    actions = (await db_session.execute(select(AuditLog.action))).scalars().all()
    assert {"report.requested", "report.generated", "report.downloaded"} <= set(actions)


async def test_a_ready_report_never_changes(
    db_session: AsyncSession,
    mine: Tenant,
    queued: MagicMock,
    paid_authenticated_async_client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await paid_authenticated_async_client.post(URL, json={"locale": "en"})
    report_id = await db_session.scalar(select(Report.id))
    await run_task(db_session, monkeypatch, report_id)
    before = await db_session.scalar(select(Report.pdf))
    mine.organization.name = "Another name"
    await db_session.commit()
    await run_task(db_session, monkeypatch, report_id)
    assert await db_session.scalar(select(Report.pdf)) == before


async def test_no_scan_last_month_means_no_report(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    queued: MagicMock,
) -> None:
    tenant = await tenant_for(db_session, test_user)
    db_session.add(score_row(tenant, date(2027, 1, 1), 80))
    await db_session.commit()

    response = await paid_authenticated_async_client.post(URL, json={"locale": "en"})

    assert response.status_code == 409
    assert (await paid_authenticated_async_client.get(URL)).json()["can_generate"] is False
    queued.assert_not_called()


async def test_a_failed_report_can_be_asked_again(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    mine: Tenant,
    queued: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await paid_authenticated_async_client.post(URL, json={"locale": "en"})
    report_id = await db_session.scalar(select(Report.id))
    broken = MagicMock(side_effect=RuntimeError("no font"))
    monkeypatch.setattr(executive_report, "render_pdf", broken)

    assert (await run_task(db_session, monkeypatch, report_id))["status"] == "failed"
    assert await db_session.scalar(select(Report.status)) == "failed"
    again = await paid_authenticated_async_client.post(URL, json={"locale": "en"})
    assert again.json()["status"] == "pending" and queued.call_count == 2


async def test_another_organization_never_sees_a_report(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    mine: Tenant,
    pro_subscription_plan: SubscriptionPlan,
    queued: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    victim = await make_tenant(db_session, "victim@example.com")
    await fill(db_session, victim, "vol-theirs")
    await pay(db_session, victim.user, pro_subscription_plan)
    token = create_access_token({"sub": str(victim.user.id)})
    client = paid_authenticated_async_client
    theirs = await client.post(
        URL, json={"locale": "en"}, headers={"Authorization": f"Bearer {token}"}
    )
    ours = await client.post(URL, json={"locale": "en"})
    for created in (theirs, ours):
        report = await db_session.scalar(select(Report).where(Report.status == "pending").limit(1))
        assert created.status_code == 202 and report is not None
        await run_task(db_session, monkeypatch, report.id)

    assert (await client.get(f"{URL}/{theirs.json()['id']}/pdf")).status_code == 404
    assert [r["id"] for r in (await client.get(URL)).json()["items"]] == [ours.json()["id"]]
    text = pdf_text((await client.get(f"{URL}/{ours.json()['id']}/pdf")).content)
    assert "vol-mine" in text and "vol-theirs" not in text
    # Settings of one organization do not reach the other.
    await client.patch(f"{URL}/settings", json={"locale": "fr", "monthly_email": False})
    await db_session.refresh(victim.organization)
    assert victim.organization.locale == "en"
    emails = (await db_session.execute(select(Member.user_id, Member.report_emails))).all()
    assert dict(row._tuple() for row in emails)[victim.user.id] is True


async def test_a_viewer_reads_and_changes_nothing(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    mine: Tenant,
    pro_subscription_plan: SubscriptionPlan,
) -> None:
    owner = User(email="o@example.com", hashed_password="x", is_active=True, email_verified=True)
    db_session.add(owner)
    await db_session.flush()
    db_session.add(Member(organization_id=mine.organization.id, user_id=owner.id, role="owner"))
    await pay(db_session, owner, pro_subscription_plan)
    member = await db_session.scalar(select(Member).where(Member.user_id == mine.user.id))
    assert member is not None
    member.role = MemberRole.VIEWER.value
    await db_session.commit()
    client = paid_authenticated_async_client

    shown = (await client.get(URL)).json()["settings"]
    assert shown == {"locale": "en", "can_change_locale": False, "monthly_email": None}
    for body in ({"locale": "fr"}, {"monthly_email": True}):
        assert (await client.patch(f"{URL}/settings", json=body)).status_code == 403


# --- monthly email ----------------------------------------------------------


async def test_the_monthly_run_sends_one_email_to_paying_owners(
    db_session: AsyncSession,
    mine: Tenant,
    pro_subscription_plan: SubscriptionPlan,
    sent: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    free = await make_tenant(db_session, "free@example.com")
    await fill(db_session, free, "vol-free")
    await pay(db_session, mine.user, pro_subscription_plan)
    mine.organization.locale = "fr"
    await db_session.commit()

    [report_id] = await executive_report.monthly_reports(db_session)
    result = await run_task(db_session, monkeypatch, report_id, send=True)

    assert result == {"status": "ready", "emails": 1}
    [call] = sent.call_args_list
    to, subject, html, text = call.args
    assert to == mine.user.email and subject.startswith("Votre cloud en décembre")
    for part in (subject, html, text):
        assert "vol-mine" not in part and "eu-west-3" not in part
    headers = call.kwargs["headers"]
    assert headers["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert f"{settings.API_V1_PREFIX}/reports/unsubscribe?token=" in headers["List-Unsubscribe"]
    # The next days, a second worker, or another language change nothing.
    assert await run_task(db_session, monkeypatch, report_id, send=True) == {
        "status": "ready",
        "emails": 0,
    }
    mine.organization.locale = "en"
    await db_session.commit()
    assert await executive_report.monthly_reports(db_session) == []
    assert sent.call_count == 1


async def test_a_mail_failure_is_tried_again(
    db_session: AsyncSession,
    mine: Tenant,
    pro_subscription_plan: SubscriptionPlan,
    sent: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await pay(db_session, mine.user, pro_subscription_plan)
    sent.return_value = False
    [report_id] = await executive_report.monthly_reports(db_session)
    await run_task(db_session, monkeypatch, report_id, send=True)

    assert await db_session.scalar(select(Report.emailed_at)) is None
    db_session.expire_all()
    assert await executive_report.monthly_reports(db_session) == [report_id]


@pytest.mark.parametrize("why", ["opted_out", "unverified", "inactive", "viewer"])
async def test_who_does_not_get_the_email(
    db_session: AsyncSession,
    mine: Tenant,
    pro_subscription_plan: SubscriptionPlan,
    sent: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    why: str,
) -> None:
    await pay(db_session, mine.user, pro_subscription_plan)
    [report_id] = await executive_report.monthly_reports(db_session)
    member = await db_session.scalar(select(Member).where(Member.user_id == mine.user.id))
    assert member is not None
    if why == "opted_out":
        member.report_emails = False
    elif why == "unverified":
        mine.user.email_verified = False
    elif why == "inactive":
        mine.user.is_active = False
    else:
        member.role = MemberRole.VIEWER.value
    await db_session.commit()
    assert (await run_task(db_session, monkeypatch, report_id, send=True))["emails"] == 0
    sent.assert_not_called()


async def test_the_link_of_the_email_turns_it_off_without_signing_in(
    async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    member = await db_session.scalar(select(Member).where(Member.user_id == mine.user.id))
    assert member is not None
    token = unsubscribe_token(member.id)
    session = create_access_token({"sub": str(member.id)})

    for wrong in ("nonsense", session, token[:-3] + "abc"):
        response = await async_client.post(f"{URL}/unsubscribe", params={"token": wrong})
        assert response.status_code == 400
    await db_session.refresh(member)
    assert member.report_emails is True
    # It opens nothing else.
    signed_in = await async_client.get(URL, headers={"Authorization": f"Bearer {token}"})
    assert signed_in.status_code == 401

    for _ in range(2):
        response = await async_client.post(
            f"{URL}/unsubscribe",
            params={"token": token},
            data={"List-Unsubscribe": "One-Click"},
        )
        assert response.status_code == 204
    await db_session.refresh(member)
    assert member.report_emails is False


async def test_old_reports_are_deleted(db_session: AsyncSession, mine: Tenant) -> None:
    for period in ("2024-12", "2025-01", "2026-12"):
        db_session.add(
            Report(
                organization_id=mine.organization.id,
                client_id=mine.client.id,
                period=period,
                locale="en",
            )
        )
    await db_session.commit()
    assert await executive_report.delete_old_reports(db_session) == 1
    kept = (await db_session.execute(select(Report.period).order_by(Report.period))).scalars()
    assert list(kept) == ["2025-01", "2026-12"]


def test_the_tasks_are_scheduled_and_loaded() -> None:
    entry = celery_app.conf.beat_schedule["send-monthly-reports"]
    assert entry["task"] == "app.workers.report_tasks.send_monthly_reports"
    assert entry["schedule"].day_of_month == {1, 2, 3, 4, 5}
    assert "app.workers.report_tasks" in celery_app.conf.include
