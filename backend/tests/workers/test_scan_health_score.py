"""The scan task stores a health score, and only after a complete scan (V0-12)."""

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine.runner import ControlRun, ControlRunStatus, EngineRunResult
from app.models.finding import HealthScore
from app.models.scan import Scan
from app.workers import tasks
from tests.checks.aws_fakes import FakeAws
from tests.factories import FX, make_tenant

REGION = "eu-west-3"
BILL = {"ResultsByTime": [{"Total": {"UnblendedCost": {"Amount": "250", "Unit": "USD"}}}]}
DENIED = ("scan_stopped_instances", REGION)
OFF = ("scan_unattached_volumes", REGION)


@pytest.mark.parametrize(
    ("failed_control", "incomplete", "disabled", "is_demo", "stored"),
    [
        (False, set(), set(), False, True),
        (False, {OFF}, {OFF}, False, True),
        (True, set(), set(), False, False),
        (False, {DENIED}, set(), False, False),
        (False, set(), set(), True, False),
    ],
    ids=["complete", "detection-turned-off", "control-failed", "legacy-denied", "demo"],
)
async def test_score_only_after_a_complete_scan(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    failed_control: bool,
    incomplete: set[tuple[str, str]],
    disabled: set[tuple[str, str]],
    is_demo: bool,
    stored: bool,
) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    tenant.account.regions = [REGION]
    scan = Scan(cloud_account_id=tenant.account.id, is_demo=is_demo)
    db_session.add(scan)
    await db_session.commit()

    @asynccontextmanager
    async def session() -> Any:
        yield db_session

    provider = SimpleNamespace(
        session=FakeAws().on("ce", "get_cost_and_usage", BILL),
        validate_credentials=AsyncMock(),
        scan_all_resources=AsyncMock(return_value=[]),
        incomplete_scans=incomplete,
        disabled_scans=disabled,
    )
    status = ControlRunStatus.FAILED if failed_control else ControlRunStatus.PASSED
    engine_result = EngineRunResult(runs=[ControlRun("AWS-01", status)])
    monkeypatch.setattr(tasks, "AsyncSessionLocal", session)
    monkeypatch.setattr(tasks, "build_aws_session", AsyncMock())
    monkeypatch.setattr(tasks, "AWSProvider", lambda **_: provider)
    monkeypatch.setattr(tasks, "current_fx_rates", AsyncMock(return_value=FX))
    monkeypatch.setattr(tasks, "send_scan_summary_email", MagicMock())
    monkeypatch.setattr(
        "app.checks.aws.scan.run_aws_controls", AsyncMock(return_value=engine_result)
    )

    await tasks._scan_cloud_account_async(MagicMock(), scan.id, tenant.account.id)

    assert scan.status == "completed"
    scores = (await db_session.execute(select(HealthScore))).scalars().all()
    assert [(s.score, s.partial) for s in scores] == ([(100, False)] if stored else [])
