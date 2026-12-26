"""The scan task stores a health score, flagged when a part is missing (V0-12)."""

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
PASSED, FAILED = ControlRunStatus.PASSED, ControlRunStatus.FAILED


@pytest.mark.parametrize(
    ("controls", "incomplete", "disabled", "stored"),
    [
        ((PASSED,), set(), set(), [(100, False)]),
        ((PASSED,), {OFF}, {OFF}, [(100, False)]),
        ((PASSED, FAILED), set(), set(), [(100, True)]),
        ((PASSED,), {DENIED}, set(), [(100, True)]),
        ((FAILED, FAILED), set(), set(), []),
    ],
    ids=["complete", "detection-turned-off", "control-failed", "legacy-denied", "nothing-ran"],
)
async def test_score_is_flagged_when_a_part_of_the_scan_is_missing(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    controls: tuple[ControlRunStatus, ...],
    incomplete: set[tuple[str, str]],
    disabled: set[tuple[str, str]],
    stored: list[tuple[int, bool]],
) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    tenant.account.regions = [REGION]
    scan = Scan(cloud_account_id=tenant.account.id)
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
    engine_result = EngineRunResult(
        runs=[ControlRun(f"AWS-{n:02d}", status) for n, status in enumerate(controls, 1)]
    )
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
    await db_session.refresh(scan)
    assert scan.duration_seconds is not None
    steps = {timing["step"] for timing in scan.step_timings or []}
    assert {"connect", "waste.scan_all_resources"} <= steps
    # Nothing was found: there is no first finding to date.
    assert scan.first_finding_at is None
    scores = (await db_session.execute(select(HealthScore))).scalars().all()
    assert [(s.score, s.checks_incomplete) for s in scores] == stored


async def test_every_region_is_scanned_and_findings_show_before_the_end(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    regions = ["eu-north-1", "us-east-1", "us-east-2", "us-west-2"]
    tenant.account.regions = regions
    scan = Scan(cloud_account_id=tenant.account.id)
    db_session.add(scan)
    await db_session.commit()

    @asynccontextmanager
    async def session() -> Any:
        yield db_session

    shown_at: list[Any] = []

    async def controls(*_args: Any, on_control: Any, **_kwargs: Any) -> EngineRunResult:
        run = ControlRun("AWS-06", ControlRunStatus.PASSED, findings=1)
        await on_control(run)
        shown_at.append(scan.first_finding_at)
        return EngineRunResult(runs=[run])

    waste = AsyncMock(return_value=[])
    provider = SimpleNamespace(
        session=FakeAws().on("ce", "get_cost_and_usage", BILL),
        validate_credentials=AsyncMock(),
        scan_all_resources=waste,
        incomplete_scans=set(),
        disabled_scans=set(),
    )
    monkeypatch.setattr(tasks, "AsyncSessionLocal", session)
    monkeypatch.setattr(tasks, "build_aws_session", AsyncMock())
    monkeypatch.setattr(tasks, "AWSProvider", lambda **_: provider)
    monkeypatch.setattr(tasks, "current_fx_rates", AsyncMock(return_value=FX))
    monkeypatch.setattr(tasks, "send_scan_summary_email", MagicMock())
    monkeypatch.setattr("app.checks.aws.scan.run_aws_controls", controls)

    task = MagicMock()
    await tasks._scan_cloud_account_async(task, scan.id, tenant.account.id)

    # Visible while the scan was still running.
    assert shown_at[0] is not None and shown_at[0] <= scan.completed_at
    assert [call.args[0] for call in waste.await_args_list] == regions
    # Buckets are listed once, not once per region.
    assert [c.kwargs["scan_global_resources"] for c in waste.await_args_list].count(True) == 1
    assert task.update_state.call_args.kwargs["meta"]["findings_found"] == 1
