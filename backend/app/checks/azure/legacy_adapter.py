"""Run detections of the legacy Azure scanner and keep only what holds true.

The scanner (``app/providers/azure.py``) is not rewritten: it finds the
candidates. Each one is then compared with what Azure says about the resource,
because some legacy detections would advise deleting something in use.
"""

import asyncio
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from app.checks.azure.common import properties, resource_group
from app.checks.azure.storage import parse_date
from app.checks.engine.base import CheckFailedError

MIN_DETACHED_DAYS = 7


class LegacyOrphan(Protocol):
    """Shape of ``app.providers.base.OrphanResourceData``."""

    resource_type: str
    resource_id: str
    resource_name: str | None
    region: str
    estimated_monthly_cost: float
    resource_metadata: dict[str, Any]


async def run_legacy_scan(
    control_id: str,
    scanner: Any,
    method: str,
    regions: Iterable[str],
    rules: dict[str, Any] | None = None,
) -> tuple[list[LegacyOrphan], CheckFailedError | None]:
    """Results of one legacy detection, and the failure if it missed a part.

    The scanner swallows its errors and returns what it has: it records them in
    ``incomplete_scans``. Without that, a failed scan would look clean.
    Its calls block, so they run in a thread. The Azure SDK already waits and
    retries on rate limits there.
    """
    if scanner is None:
        raise CheckFailedError(control_id, "NoScanner")
    wanted = sorted(set(regions))
    # The full legacy scan may have run before, on the same scanner: only a
    # failure of this run counts.
    scanner.incomplete_scans -= {(method, region) for region in wanted}

    async def every_region() -> list[LegacyOrphan]:
        found: list[LegacyOrphan] = []
        for region in wanted:
            found.extend(await getattr(scanner, method)(region, rules))
        return found

    orphans = await asyncio.to_thread(asyncio.run, every_region())
    if any((method, region) in scanner.incomplete_scans for region in wanted):
        return orphans, CheckFailedError(control_id, "LegacyScanIncomplete", method)
    return orphans, None


# --- what Azure says about each candidate ----------------------------------


def disk_is_unattached(disk: dict[str, Any], now: datetime | None = None) -> bool:
    """False for "Reserved": that disk belongs to a deallocated machine.

    Also false for a disk detached a few days ago (often a move in progress)
    and for the replicas Azure Site Recovery keeps detached on purpose.
    """
    values = properties(disk)
    if values.get("diskState") != "Unattached" or disk.get("managedBy"):
        return False
    if str(disk.get("name", "")).lower().endswith("-asrreplica"):
        return False
    changed = parse_date(values.get("LastOwnershipUpdateTime") or values.get("timeCreated"))
    current = now or datetime.now(UTC)
    return changed is None or current - changed >= timedelta(days=MIN_DETACHED_DAYS)


def public_ip_is_unused(address: dict[str, Any]) -> bool:
    """The scanner only looks at network cards: a NAT gateway uses the IP too."""
    values = properties(address)
    return not any(
        values.get(link)
        for link in (
            "ipConfiguration",
            "natGateway",
            "linkedPublicIPAddress",
            "servicePublicIPAddress",
            "publicIPPrefix",  # billed with its range, not alone
        )
    )


def snapshot_source_is_gone(
    snapshot: dict[str, Any], subscription_scope: str, existing_ids: set[str]
) -> bool:
    """The source was in this subscription and is in it no more."""
    source = str((properties(snapshot).get("creationData") or {}).get("sourceResourceId") or "")
    source = source.lower()
    if not source.startswith(f"{subscription_scope.lower()}/"):
        return False  # another subscription: we cannot tell
    if "/providers/microsoft.compute/" not in source or source in existing_ids:
        return False
    # Azure Backup manages the life of its own snapshots.
    return not resource_group(str(snapshot["id"])).lower().startswith("azurebackuprg")


def load_balancer_is_empty(balancer: dict[str, Any]) -> bool:
    """No backend, no NAT rule towards a machine, not owned by AKS."""
    values = properties(balancer)
    if any(
        properties(r).get("backendIPConfiguration") for r in values.get("inboundNatRules") or []
    ):
        return False
    for pool in values.get("backendAddressPools") or []:
        if properties(pool).get("backendIPConfigurations"):
            return False
        if properties(pool).get("loadBalancerBackendAddresses"):
            return False
    return not resource_group(str(balancer["id"])).lower().startswith("mc_")


def billed_rules(balancer: dict[str, Any]) -> int:
    """A Standard load balancer without any rule costs nothing."""
    values = properties(balancer)
    return len(values.get("loadBalancingRules") or []) + len(values.get("outboundRules") or [])
