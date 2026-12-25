"""Run the registered AWS controls as part of a scan."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

import app.checks.aws  # noqa: F401 - registers the AWS controls
from app.checks.engine.base import ENGINE_VERSION, Check, CheckContext
from app.checks.engine.registry import CheckRegistry, registry
from app.checks.engine.runner import (
    ControlRun,
    ControlRunStatus,
    EngineRunResult,
    OnControl,
    run_checks,
)
from app.core.concurrency import RegionLanes
from app.domain.money import FxRates
from app.domain.scan_timing import ScanTimer

# Controls that answer in a few account-level calls, whatever the size of the
# account: they go first so that the first finding shows up early.
FAST_CONTROLS = ("AWS-09", "AWS-06", "AWS-07", "AWS-08")


def aws_checks_fastest_first(checks: CheckRegistry) -> list[Check]:
    return sorted(
        checks.for_provider("aws"),
        key=lambda check: (
            FAST_CONTROLS.index(check.spec.id)
            if check.spec.id in FAST_CONTROLS
            else len(FAST_CONTROLS)
        ),
    )


class EngineNotRunnableError(RuntimeError):
    """The account cannot go through the engine yet (no organization...)."""


def build_context(account: Any, scan: Any, session: Any, regions: list[str]) -> CheckContext:
    if account.organization_id is None:
        raise EngineNotRunnableError("account has no organization")
    return CheckContext(
        organization_id=account.organization_id,
        cloud_account_id=account.id,
        provider="aws",
        account_identifier=account.account_identifier,
        account_name=account.account_name,
        billing_currency=account.billing_currency or "USD",
        regions=tuple(regions),
        client_id=account.client_id,
        scan_id=scan.id,
        is_demo=bool(getattr(scan, "is_demo", False)),
        session=session,
    )


async def run_aws_controls(
    db: AsyncSession,
    account: Any,
    scan: Any,
    session: Any,
    regions: list[str],
    fx: FxRates,
    checks: CheckRegistry = registry,
    timer: ScanTimer | None = None,
    lanes: RegionLanes | None = None,
    on_control: OnControl | None = None,
) -> EngineRunResult:
    """Run every AWS control, store findings, note the outcome on the scan.

    Flushes, does not commit. A control that fails is written to
    ``scan.error_message``: the scan is not presented as clean.
    """
    try:
        context = build_context(account, scan, session, regions)
    except EngineNotRunnableError as exc:
        aws_checks = checks.for_provider("aws")
        result = EngineRunResult(
            runs=[
                ControlRun(c.spec.id, ControlRunStatus.FAILED, error=str(exc)) for c in aws_checks
            ]
        )
    else:
        result = await run_checks(
            db,
            context,
            aws_checks_fastest_first(checks),
            fx,
            timer=timer,
            lanes=lanes,
            on_control=on_control,
        )
    scan.engine_version = ENGINE_VERSION
    summary = result.error_summary()
    if summary:
        scan.error_message = summary
    return result
