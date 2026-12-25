"""Public demo (V0-19): open to anyone, read only, never a real organization."""

import subprocess
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.demo import router
from app.domain.findings_service import utcnow
from app.models.finding import Finding
from app.models.organization import AuditLog, Organization
from app.models.scan import Scan
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.workers import tasks
from app.workers.celery_app import celery_app
from tests.demo.test_demo_data import EMAIL, FX, _real_customer, _seed, seed_demo


@pytest.fixture
async def paid_plan(db_session: AsyncSession) -> SubscriptionPlan:
    plan = SubscriptionPlan(
        name="starter",
        display_name="Starter",
        price_monthly=Decimal("149"),
        currency="EUR",
        is_active=True,
        has_finding_details=True,
    )
    db_session.add(plan)
    await db_session.commit()
    return plan


async def test_a_visitor_sees_the_paid_view_without_an_account(
    async_client: AsyncClient, db_session: AsyncSession
) -> None:
    await _seed(db_session)  # seeded on the free plan: the page is the paid view anyway

    response = await async_client.get("/api/v1/demo/actions")

    assert response.status_code == 200
    page = response.json()
    assert page["redacted"] is False
    assert page["hidden"] == 0
    assert page["health_score"]["score"] > 0
    assert page["items"][0]["finding"]["fix_guidance"]["cli"]
    resolved = await async_client.get("/api/v1/demo/findings", params={"status": "resolved"})
    assert [f["status"] for f in resolved.json()["items"]] == ["resolved"]


async def test_real_data_never_shows(async_client: AsyncClient, db_session: AsyncSession) -> None:
    await _real_customer(db_session)
    for path in ("actions", "findings"):
        assert (await async_client.get(f"/api/v1/demo/{path}")).status_code == 404

    organization = await _seed(db_session)
    demo_ids = {
        str(i)
        for i in (
            await db_session.execute(
                select(Finding.id).where(Finding.organization_id == organization.id)
            )
        ).scalars()
    }
    actions = (await async_client.get("/api/v1/demo/actions?limit=100")).json()["items"]
    findings = (await async_client.get("/api/v1/demo/findings?limit=100")).json()["items"]
    assert actions and {a["finding"]["id"] for a in actions} <= demo_ids
    assert {f["id"] for f in findings} == demo_ids


async def test_the_demo_is_read_only(async_client: AsyncClient, db_session: AsyncSession) -> None:
    await _seed(db_session)
    assert {method for route in router.routes for method in route.methods} == {"GET"}  # type: ignore[attr-defined]
    before = await db_session.scalar(select(func.count()).select_from(AuditLog))

    page = (await async_client.get("/api/v1/demo/actions")).json()
    finding = page["items"][0]["finding"]

    # A visitor holds no token, so the routes that write stay closed.
    for url in (
        f"/api/v1/findings/{finding['id']}/status",
        f"/api/v1/assets/{finding['resource_pk']}",
    ):
        assert (await async_client.patch(url, json={})).status_code in (401, 403)
    # And looking leaves no trace in the database.
    assert await db_session.scalar(select(func.count()).select_from(AuditLog)) == before


async def test_refresh_moves_the_dates_and_keeps_the_sign_in(
    db_session: AsyncSession, paid_plan: SubscriptionPlan
) -> None:
    await _seed(db_session, paid=True, now=utcnow() - timedelta(days=10))
    password = await db_session.scalar(select(User.hashed_password).where(User.email == EMAIL))

    organization = await seed_demo.refresh_demo(db_session, fx=FX)
    await db_session.commit()

    assert organization is not None
    assert await db_session.scalar(select(func.count()).select_from(Organization)) == 1
    assert (
        await db_session.scalar(select(User.hashed_password).where(User.email == EMAIL)) == password
    )
    latest = await db_session.scalar(select(func.max(Scan.completed_at)))
    assert latest > utcnow() - timedelta(minutes=5)
    plans = (await db_session.execute(select(UserSubscription.plan_id))).scalars().all()
    assert plans == [paid_plan.id]


async def test_refresh_never_creates_the_first_demo(db_session: AsyncSession) -> None:
    await _real_customer(db_session)
    before = await db_session.scalar(select(func.count()).select_from(Organization))
    assert await seed_demo.refresh_demo(db_session, fx=FX) is None
    assert await db_session.scalar(select(func.count()).select_from(Organization)) == before


def test_the_nightly_task_runs_the_dedicated_script(monkeypatch: pytest.MonkeyPatch) -> None:
    run = MagicMock()
    monkeypatch.setattr(subprocess, "run", run)
    tasks.refresh_demo_data()
    command, options = run.call_args.args[0], run.call_args.kwargs
    assert command[1:] == ["scripts/seed_demo.py", "--refresh"]
    assert (options["cwd"] / command[1]).is_file()
    assert options["check"] is True
    scheduled = {entry["task"] for entry in celery_app.conf.beat_schedule.values()}
    assert "app.workers.tasks.refresh_demo_data" in scheduled
