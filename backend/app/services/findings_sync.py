"""Write the legacy AWS waste detections into the unified findings table.

Runs after the legacy scan has saved ``orphan_resources``: the legacy tables
stay the source of the current interface, ``findings`` is written next to
them until the interface moves over (dual write).
"""

import uuid
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.aws.finops import AWS_FINOPS_CONTROLS, CONTROL_SOURCES
from app.checks.aws.legacy_adapter import LegacyOrphan, adapt_aws_orphans
from app.checks.engine import CheckContext, persist_drafts, sync_control_specs
from app.core.config import settings
from app.domain.findings_service import resolve_missing
from app.domain.money import FxRates, StaticFxRates
from app.models.cloud_account import CloudAccount

logger = structlog.get_logger(__name__)


def configured_fx_rates() -> FxRates:
    """EUR/USD from settings until a dated rate source exists (V0-12)."""
    return StaticFxRates("EUR", {"USD": Decimal(settings.FX_USD_PER_EUR)})


@dataclass
class FindingsSyncResult:
    skipped_reason: str | None = None
    stored: dict[str, int] = field(default_factory=dict)
    resolved: dict[str, int] = field(default_factory=dict)


def _complete_regions(
    control_id: str,
    regions_scanned: Iterable[str],
    incomplete_scans: Collection[tuple[str, str]],
) -> list[str]:
    sources = CONTROL_SOURCES[control_id]
    return [
        region
        for region in regions_scanned
        if not any((method, region) in incomplete_scans for method in sources)
    ]


async def sync_aws_legacy_findings(
    db: AsyncSession,
    *,
    account: CloudAccount,
    scan_id: uuid.UUID | None,
    orphans: Iterable[LegacyOrphan],
    regions_scanned: Collection[str],
    incomplete_scans: Collection[tuple[str, str]],
    fx: FxRates,
    is_demo: bool = False,
    now: datetime | None = None,
) -> FindingsSyncResult:
    """Store the findings of one AWS scan and resolve those it no longer sees.

    Flushes but does not commit. A finding is resolved only in a region where
    every legacy scan feeding its control ran to the end.
    """
    if account.organization_id is None:
        # Invisible to org-scoped queries anyway; V0-06 backfills these.
        logger.warning("findings_sync.skipped_no_organization", cloud_account_id=str(account.id))
        return FindingsSyncResult(skipped_reason="no_organization")

    context = CheckContext(
        organization_id=account.organization_id,
        cloud_account_id=account.id,
        provider="aws",
        account_identifier=account.account_identifier,
        account_name=account.account_name,
        billing_currency=account.billing_currency,
        regions=tuple(regions_scanned),
        client_id=account.client_id,
        scan_id=scan_id,
        is_demo=is_demo,
    )
    result = FindingsSyncResult()

    await sync_control_specs(db, AWS_FINOPS_CONTROLS)
    drafts_by_control = adapt_aws_orphans(orphans, account.account_identifier)

    seen_keys: set[str] = set()
    for spec in AWS_FINOPS_CONTROLS:
        drafts = drafts_by_control.get(spec.id, [])
        if not drafts:
            continue
        stored = await persist_drafts(db, context, spec, drafts, fx, now=now)
        seen_keys.update(finding.dedup_key for finding in stored)
        result.stored[spec.id] = len(stored)

    # Only controls with a legacy source: AWS-20 has none and never resolves.
    for control_id in CONTROL_SOURCES:
        regions = _complete_regions(control_id, regions_scanned, incomplete_scans)
        resolved = await resolve_missing(
            db,
            organization_id=account.organization_id,
            cloud_account_id=account.id,
            seen_dedup_keys=seen_keys,
            control_ids=[control_id],
            scan_complete=True,
            regions=regions,
            now=now,
        )
        if resolved:
            result.resolved[control_id] = len(resolved)

    return result


async def sync_aws_legacy_findings_safely(
    db: AsyncSession, **kwargs: object
) -> FindingsSyncResult | None:
    """Run the sync in a savepoint and commit it; never break the legacy scan.

    Call it once the legacy results are committed. On failure the savepoint is
    rolled back and the error logged: the legacy scan result stands.
    """
    try:
        async with db.begin_nested():
            result = await sync_aws_legacy_findings(db, **kwargs)  # type: ignore[arg-type]
        await db.commit()
    except Exception as exc:  # noqa: BLE001 - the legacy scan must not fail here
        logger.error(
            "findings_sync.failed",
            cloud_account_id=str(getattr(kwargs.get("account"), "id", None)),
            error_type=type(exc).__name__,
            error=str(exc),
        )
        return None
    logger.info(
        "findings_sync.done",
        stored=result.stored,
        resolved=result.resolved,
        skipped=result.skipped_reason,
    )
    return result
