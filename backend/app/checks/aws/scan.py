"""Run the registered AWS controls as part of a scan."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

import app.checks.aws  # noqa: F401 - registers the AWS controls
from app.checks.engine.base import ENGINE_VERSION, CheckContext
from app.checks.engine.registry import CheckRegistry, registry
from app.checks.engine.runner import ControlRun, ControlRunStatus, EngineRunResult, run_checks
from app.domain.money import DEFAULT_DISPLAY_CURRENCY, StaticFxRates


class EngineNotRunnableError(RuntimeError):
    """The account cannot go through the engine yet (no organization...)."""


# No dated exchange-rate source before V0-12. The exposure controls only
# report zero savings, which convert without a rate; a control that reports a
# real saving in another currency fails loudly instead of using a made-up rate.
NO_FX = StaticFxRates(DEFAULT_DISPLAY_CURRENCY, {})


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
    checks: CheckRegistry = registry,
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
        result = await run_checks(db, context, checks.for_provider("aws"), NO_FX)
    scan.engine_version = ENGINE_VERSION
    summary = result.error_summary()
    if summary:
        scan.error_message = summary
    return result
