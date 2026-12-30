"""The scan task queues the alert, which replaces the plain end-of-scan email (V1-04)."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine.runner import ControlRun, ControlRunStatus, EngineRunResult
from app.models.scan import Scan
from app.models.user_subscription import UserSubscription
from app.workers import tasks
from tests.checks.aws_fakes import FakeAws
from tests.factories import FX
from tests.notifications.helpers import deliveries, found, paid_tenant


@pytest.mark.parametrize(
    ("paid", "critical", "alerts", "summaries"),
    [(True, True, 1, 0), (True, False, 0, 1), (False, True, 0, 1)],
    ids=["alert", "nothing-urgent", "free"],
)
async def test_one_email_at_the_end_of_a_scan(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    paid: bool,
    critical: bool,
    alerts: int,
    summaries: int,
) -> None:
    tenant = await paid_tenant(db_session, "owner@example.com")
    if not paid:
        (await db_session.execute(select(UserSubscription))).scalar_one().status = "canceled"
    tenant.account.regions = ["eu-west-3"]
    scan = Scan(cloud_account_id=tenant.account.id)
    db_session.add(scan)
    await db_session.commit()

    @asynccontextmanager
    async def session() -> Any:
        yield db_session

    async def controls(*_args: Any, **_kwargs: Any) -> EngineRunResult:
        if critical:
            await found(db_session, tenant, "")
        return EngineRunResult(runs=[ControlRun("AWS-01", ControlRunStatus.PASSED)])

    summary = MagicMock()
    provider = SimpleNamespace(
        session=FakeAws(),
        validate_credentials=AsyncMock(),
        scan_all_resources=AsyncMock(return_value=[]),
        incomplete_scans=set(),
        disabled_scans=set(),
    )
    monkeypatch.setattr(tasks, "AsyncSessionLocal", session)
    monkeypatch.setattr(tasks, "build_aws_session", AsyncMock())
    monkeypatch.setattr(tasks, "AWSProvider", lambda **_: provider)
    monkeypatch.setattr(tasks, "current_fx_rates", AsyncMock(return_value=FX))
    monkeypatch.setattr(tasks, "send_scan_summary_email", summary)
    monkeypatch.setattr("app.checks.aws.scan.run_aws_controls", controls)

    result = await tasks._scan_cloud_account_async(MagicMock(), scan.id, tenant.account.id)

    assert result["status"] == "completed"
    assert len(await deliveries(db_session)) == alerts
    assert summary.call_count == summaries
