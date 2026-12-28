"""Run the registered Azure controls as part of a scan."""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

import app.checks.azure  # noqa: F401 - registers the Azure controls
from app.checks.azure.client import AzureCaller, AzureSession
from app.checks.azure.pricing import CostBook
from app.checks.engine.base import ENGINE_VERSION, CheckContext
from app.checks.engine.registry import CheckRegistry, registry
from app.checks.engine.runner import (
    ControlRun,
    ControlRunStatus,
    EngineRunResult,
    OnControl,
    run_checks,
)
from app.domain.money import FxRates
from app.domain.scan_timing import ScanTimer


def azure_session(provider: Any) -> AzureSession:
    """Session of the controls, on the connection of the legacy scanner."""
    return AzureSession(
        credential=provider.azure_credential(),
        subscription_id=provider.subscription_id,
        resource_groups=tuple(provider.resource_groups),
        scanner=provider,
    )


async def run_azure_controls(
    db: AsyncSession,
    account: Any,
    scan: Any,
    session: AzureSession,
    fx: FxRates,
    checks: CheckRegistry = registry,
    timer: ScanTimer | None = None,
    on_control: OnControl | None = None,
) -> EngineRunResult:
    """Run every Azure control on the whole subscription and store the findings.

    Flushes, does not commit. The caller writes ``result.error_summary()`` on
    the scan: one with a failed control is not presented as clean.
    """
    azure_checks = checks.for_provider("azure")
    scan.engine_version = ENGINE_VERSION
    if account.organization_id is None:
        reason = "account has no organization"
        return EngineRunResult(
            runs=[
                ControlRun(c.spec.id, ControlRunStatus.FAILED, error=reason) for c in azure_checks
            ]
        )
    costs = CostBook(account.billing_currency or "USD", transport=session.transport)
    context = CheckContext(
        organization_id=account.organization_id,
        cloud_account_id=account.id,
        provider="azure",
        account_identifier=session.subscription_id,
        account_name=account.account_name,
        billing_currency=costs.currency,
        client_id=account.client_id,
        scan_id=scan.id,
        session=session,
        shared={"azure.costs": costs},
    )
    result = await run_checks(db, context, azure_checks, fx, timer=timer, on_control=on_control)
    # Last: Azure can slow this query down, and it must not delay the first finding.
    # A billed cost already carries its own currency.
    currency = await costs.billing_currency(AzureCaller("billing-currency", session))
    if currency:
        account.billing_currency = currency
    return result
