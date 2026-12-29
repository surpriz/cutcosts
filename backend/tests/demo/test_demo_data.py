"""Demo data (V0-16): always flagged, never in a real figure, visible as a demo."""

import importlib.util
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient
from pypdf import PdfReader
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import persist_drafts
from app.core.security import create_access_token
from app.domain.money import Money
from app.models.cloud_account import CloudAccount
from app.models.finding import Finding, HealthScore, Report, SavingsLedger
from app.models.organization import Member, Organization
from app.models.scan import Scan
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_preferences import UserPreferences
from app.schemas.finding import MASKED_IDENTIFIER
from app.services import executive_report
from app.services.health_score import store_health_score
from app.services.ml_data_collector import has_ml_consent
from app.services.savings import identified_savings
from app.workers import tasks
from tests.factories import (
    FX,
    IDLE_VOLUME,
    PUBLIC_BUCKET,
    Tenant,
    add_controls,
    make_tenant,
    volume_draft,
)

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "seed_demo.py"
EMAIL = "demo@example.com"
PASSWORD = "not-a-real-password"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("seed_demo", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


seed_demo = _load()


async def _seed(db: AsyncSession, **options: Any) -> Organization:
    organization: Organization = await seed_demo.seed_demo(
        db, email=EMAIL, password=PASSWORD, fx=FX, **options
    )
    await db.commit()
    return organization


async def _demo_account(db: AsyncSession) -> CloudAccount:
    return (
        await db.execute(
            select(CloudAccount).where(CloudAccount.is_demo, CloudAccount.provider == "aws")
        )
    ).scalar_one()


async def _real_customer(db: AsyncSession) -> Tenant:
    tenant = await make_tenant(db, "real@example.com")
    await add_controls(db, IDLE_VOLUME, PUBLIC_BUCKET)
    await persist_drafts(db, tenant.context(), IDLE_VOLUME, [volume_draft("vol-1", "25")], FX)
    await persist_drafts(db, tenant.context(), PUBLIC_BUCKET, [volume_draft("b", "0")], FX)
    await db.commit()
    return tenant


def _sign_in(client: AsyncClient, user_id: uuid.UUID) -> None:
    token = create_access_token(data={"sub": str(user_id)}, expires_delta=timedelta(minutes=5))
    client.headers["Authorization"] = f"Bearer {token}"


async def _demo_user_id(db: AsyncSession, organization: Organization) -> uuid.UUID:
    return (
        await db.execute(select(Member.user_id).where(Member.organization_id == organization.id))
    ).scalar_one()


# --- everything the script writes carries the flag --------------------------


async def test_every_row_of_the_script_is_flagged(db_session: AsyncSession) -> None:
    organization = await _seed(db_session)

    assert organization.is_demo is True
    for model in (CloudAccount, Scan, Finding, SavingsLedger, Report):
        flags = (await db_session.execute(select(model.is_demo))).scalars().all()
        assert flags and all(flags), model.__name__

    findings = (await db_session.execute(select(Finding))).scalars().all()
    assert {"delete", "optimize", "secure"} <= {f.action_type for f in findings}
    assert {f.control_id for f in findings if f.status == "resolved"} == {
        "AWS-04",
        "AWS-07",
        "AWS-14",
        "AWS-15",
        "AWS-18",
    }
    # The scan screen and the priority actions must tell the same amount.
    accounts = (await db_session.execute(select(CloudAccount))).scalars().all()
    assert {(a.provider, a.billing_currency) for a in accounts} == {
        ("aws", "USD"),
        ("azure", "EUR"),
    }
    for account in accounts:
        latest = await db_session.scalar(
            select(Scan.estimated_monthly_waste)
            .where(Scan.cloud_account_id == account.id)
            .order_by(Scan.created_at.desc())
            .limit(1)
        )
        mine = [f for f in findings if f.cloud_account_id == account.id]
        assert {f.currency for f in mine} == {account.billing_currency}
        possible = sum(f.monthly_saving for f in mine if f.status == "open")
        assert possible == Decimal(str(latest))
    scores = (await db_session.execute(select(HealthScore).order_by(HealthScore.date))).scalars()
    history = [(score.score, score.partial) for score in scores]
    # Six closed months and today, better and better.
    assert len(history) == 7 and history == sorted(history)
    assert all(0 < score < 100 and not partial for score, partial in history)


async def test_account_holds_nothing_to_connect_with(db_session: AsyncSession) -> None:
    await _seed(db_session)
    for account in (await db_session.execute(select(CloudAccount))).scalars().all():
        assert account.credentials_encrypted is None
        assert account.role_arn is None and account.external_id is None
        assert account.azure_tenant_id is None and account.azure_principal_id is None
        assert account.scheduled_scan_enabled is False


# --- no demo data without the flag, no real data under it -------------------


@pytest.mark.parametrize("demo_organization", [True, False])
async def test_database_refuses_a_flag_that_differs_from_the_organization(
    db_session: AsyncSession, demo_organization: bool
) -> None:
    await _real_customer(db_session)
    await _seed(db_session)
    account = (
        await db_session.execute(
            select(CloudAccount).where(
                CloudAccount.is_demo.is_(demo_organization), CloudAccount.provider == "aws"
            )
        )
    ).scalar_one()
    finding = (
        (await db_session.execute(select(Finding).where(Finding.is_demo.is_(demo_organization))))
        .scalars()
        .first()
    )
    assert finding is not None
    wrong = not demo_organization
    copied = {
        c.key: getattr(finding, c.key)
        for c in Finding.__table__.columns
        if c.key not in ("id", "dedup_key", "is_demo")
    }
    rows = [
        CloudAccount(
            user_id=account.user_id,
            organization_id=account.organization_id,
            provider="aws",
            account_name="x",
            account_identifier="000000000001",
            is_demo=wrong,
        ),
        Scan(cloud_account_id=account.id, is_demo=wrong),
        Finding(**copied, dedup_key="other", is_demo=wrong),
        SavingsLedger(
            organization_id=account.organization_id,
            finding_id=(
                await db_session.execute(
                    select(Finding.id).where(
                        Finding.is_demo.is_(demo_organization), Finding.monthly_saving == 0
                    )
                )
            )
            .scalars()
            .first(),
            amount=Decimal("10"),
            currency="USD",
            is_demo=wrong,
        ),
    ]
    for row in rows:
        with pytest.raises(IntegrityError, match="(?i)foreign key"):
            async with db_session.begin_nested():
                db_session.add(row)
                await db_session.flush()


async def test_flag_of_an_organization_with_data_cannot_change(db_session: AsyncSession) -> None:
    organization = await _seed(db_session)
    with pytest.raises(IntegrityError, match="(?i)foreign key"):
        async with db_session.begin_nested():
            organization.is_demo = False
            await db_session.flush()


# --- real figures do not move -----------------------------------------------


async def test_no_real_figure_changes_when_demo_data_is_added(
    async_client: AsyncClient, db_session: AsyncSession, test_superuser: User
) -> None:
    real = await _real_customer(db_session)
    _sign_in(async_client, test_superuser.id)

    async def figures() -> dict[str, Any]:
        start = datetime(2020, 1, 1)
        score = await store_health_score(db_session, real.client, FX)
        admin = await async_client.get("/api/v1/admin/stats")
        ml = await async_client.get("/api/v1/admin/ml-stats")
        assert admin.status_code == ml.status_code == 200
        return {
            "public_counter": await identified_savings(db_session),
            "guarantee": await identified_savings(
                db_session, organization_id=real.organization.id, since=start
            ),
            "admin": admin.json(),
            "ml": ml.json(),
            "score": (score.score, score.risk_penalty, score.waste_penalty),
        }

    before = await figures()
    demo = await _seed(db_session)
    demo_ledger = select(func.count()).select_from(SavingsLedger).where(SavingsLedger.is_demo)
    assert (await db_session.scalar(demo_ledger) or 0) > 0

    assert await figures() == before
    assert before["public_counter"] == [Money(Decimal("25"), "USD")]
    assert await identified_savings(db_session, organization_id=demo.id) == []


async def test_savings_period_bounds(db_session: AsyncSession) -> None:
    await _real_customer(db_session)
    entry = (await db_session.execute(select(SavingsLedger))).scalar_one()
    entry.identified_at = at = datetime(2027, 1, 10)
    await db_session.flush()
    later = at + timedelta(days=90)

    assert len(await identified_savings(db_session, since=at, until=later)) == 1
    assert await identified_savings(db_session, until=at) == []
    assert await identified_savings(db_session, since=later) == []


async def test_demo_user_never_feeds_the_ml_datasets(db_session: AsyncSession) -> None:
    real = await _real_customer(db_session)
    demo_user = await _demo_user_id(db_session, await _seed(db_session))
    for user_id in (real.user.id, demo_user):
        db_session.add(UserPreferences(user_id=user_id, ml_data_collection_consent=True))
    await db_session.commit()

    assert await has_ml_consent(db_session, real.user.id) is True
    assert await has_ml_consent(db_session, demo_user) is False


# --- production paths never touch it ----------------------------------------


async def test_api_refuses_to_connect_or_scan(
    async_client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    organization = await _seed(db_session)
    account = await _demo_account(db_session)
    account_id = str(account.id)
    _sign_in(async_client, await _demo_user_id(db_session, organization))
    delay = MagicMock()
    monkeypatch.setattr("app.api.v1.scans.scan_cloud_account", delay)
    scans = await db_session.scalar(select(func.count()).select_from(Scan))

    role = {"aws_account_id": "210987654321", "account_name": "x"}
    azure = {"provider": "azure", "account_name": "x", "account_identifier": "x"}
    calls = [
        ("POST", "/api/v1/scans/", {"cloud_account_id": account_id}),
        ("POST", "/api/v1/scans/inventory", {"cloud_account_id": account_id}),
        ("POST", "/api/v1/accounts/", azure),
        ("PATCH", f"/api/v1/accounts/{account_id}", {"account_name": "x"}),
        ("POST", f"/api/v1/accounts/{account_id}/validate", None),
        ("POST", "/api/v1/accounts/aws/role", role),
        ("POST", f"/api/v1/accounts/{account_id}/aws/role/verify", None),
    ]
    for method, url, body in calls:
        response = await async_client.request(method, url, json=body)
        assert response.status_code == 409, (method, url, response.status_code, response.text)

    delay.delay.assert_not_called()
    assert await db_session.scalar(select(func.count()).select_from(Scan)) == scans


async def test_worker_and_scheduler_skip_demo(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = await _real_customer(db_session)
    await _seed(db_session)
    account = await _demo_account(db_session)
    scan = (
        (await db_session.execute(select(Scan).where(Scan.is_demo).order_by(Scan.created_at)))
        .scalars()
        .first()
    )
    assert scan is not None
    # Even if someone turned scheduled scans on.
    for each in (account, real.account):
        each.scheduled_scan_enabled = True
        each.scheduled_scan_frequency = "daily"
        each.scheduled_scan_hour = datetime.utcnow().hour
    await db_session.commit()

    @asynccontextmanager
    async def session() -> Any:
        yield db_session

    aws, task = AsyncMock(), MagicMock()
    monkeypatch.setattr(tasks, "AsyncSessionLocal", session)
    monkeypatch.setattr(tasks, "build_aws_session", aws)
    monkeypatch.setattr(tasks, "scan_cloud_account", task)

    refused = await tasks._scan_cloud_account_async(MagicMock(), scan.id, account.id)
    assert "error" in refused and scan.status == "completed"
    aws.assert_not_called()

    skipped = await tasks._scan_cloud_account_scheduled_async(account.id)
    assert skipped["status"] == "skipped"

    result = await tasks._check_and_trigger_scheduled_scans_async()
    assert result["scans_triggered"] == 1
    assert [call.args[1] for call in task.delay.call_args_list] == [str(real.account.id)]


# --- the demo is visible, and says what it is -------------------------------


async def test_me_tells_the_interface_to_show_the_banner(
    async_client: AsyncClient, db_session: AsyncSession
) -> None:
    real = await _real_customer(db_session)
    demo_user = await _demo_user_id(db_session, await _seed(db_session))

    for user_id, expected in ((demo_user, True), (real.user.id, False)):
        _sign_in(async_client, user_id)
        assert (await async_client.get("/api/v1/auth/me")).json()["is_demo"] is expected


@pytest.mark.parametrize("paid", [False, True])
async def test_demo_screens_show_the_demo_and_keep_the_paywall(
    async_client: AsyncClient,
    db_session: AsyncSession,
    pro_subscription_plan: SubscriptionPlan,
    paid: bool,
) -> None:
    real = await _real_customer(db_session)
    organization = await _seed(db_session, paid=paid)
    _sign_in(async_client, await _demo_user_id(db_session, organization))

    body = (await async_client.get("/api/v1/actions")).json()
    assert body["total"] > 3 and body["health_score"] is not None
    assert body["redacted"] is not paid
    if paid:
        assert {i["finding"]["provider"] for i in body["items"]} == {"aws", "azure"}
    identifier = body["items"][0]["finding"]["resource_identifier"]
    assert (identifier != MASKED_IDENTIFIER) is paid
    # The volume both unattached and unencrypted: one action closes the flaw too.
    if paid:
        assert any(item["closes"] for item in body["items"])

    _sign_in(async_client, real.user.id)
    assert (await async_client.get("/api/v1/actions")).json()["total"] == 2


# --- the script itself ------------------------------------------------------


async def test_script_refuses_an_existing_address_or_a_weak_password(
    db_session: AsyncSession,
) -> None:
    await make_tenant(db_session, EMAIL)
    with pytest.raises(seed_demo.DemoSeedError, match="already"):
        await _seed(db_session)
    with pytest.raises(seed_demo.DemoSeedError, match="password"):
        await seed_demo.seed_demo(db_session, email="d@example.com", password="", fx=FX)
    assert await db_session.scalar(select(func.count()).select_from(Organization)) == 1


async def test_delete_removes_the_demo_and_only_the_demo(db_session: AsyncSession) -> None:
    real = await _real_customer(db_session)
    real_user, real_org = real.user.id, real.organization.id
    await _seed(db_session)

    assert await seed_demo.delete_demo(db_session) == 1
    await db_session.commit()

    assert (await db_session.execute(select(User.id))).scalars().all() == [real_user]
    assert (await db_session.execute(select(Organization.id))).scalars().all() == [real_org]
    for model in (CloudAccount, Scan, Finding, SavingsLedger):
        flags = (await db_session.execute(select(model.is_demo))).scalars().all()
        assert not any(flags), model.__name__
    await _seed(db_session)  # and it can be created again


# --- executive report (V1-03) -----------------------------------------------


async def test_the_demo_report_says_it_is_a_demonstration_and_is_never_emailed(
    async_client: AsyncClient,
    db_session: AsyncSession,
    pro_subscription_plan: SubscriptionPlan,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    send = MagicMock(return_value=True)
    monkeypatch.setattr(executive_report, "send_email", send)
    organization = await _seed(db_session, paid=True)
    _sign_in(async_client, await _demo_user_id(db_session, organization))

    items = (await async_client.get("/api/v1/reports")).json()["items"]
    assert {(item["locale"], item["status"]) for item in items} == {
        ("en", "ready"),
        ("fr", "ready"),
    }
    marks = {"en": "Demonstration: made-up", "fr": "Démonstration : entreprise"}
    for item in items:
        response = await async_client.get(f"/api/v1/reports/{item['id']}/pdf")
        text = "".join(p.extract_text() for p in PdfReader(BytesIO(response.content)).pages)
        assert marks[item["locale"]] in text
        assert "-demo" in response.headers["content-disposition"]

    assert await executive_report.monthly_reports(db_session) == []
    result = await executive_report.generate(uuid.UUID(items[0]["id"]), db_session, send=True)
    assert result == {"status": "ready", "emails": 0}
    send.assert_not_called()
