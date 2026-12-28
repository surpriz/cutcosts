"""AZ-14 to AZ-19: waste found by the legacy scanner, confirmed, then priced.

Default severity low for all: waste costs money, it opens no hole.

Each control asks the legacy detection for candidates in every region where
the subscription has such resources, checks each one against what Azure says
(``legacy_adapter``), and prices it on the real bill (``pricing``). The amounts
of the legacy scanner are US list prices written in the code: never used here.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.checks.azure import fix_guidance as guidance
from app.checks.azure import legacy_adapter as legacy
from app.checks.azure.common import AzureCheck, properties, resource_ref
from app.checks.azure.finops import (
    LOAD_BALANCER_WITHOUT_BACKEND,
    SNAPSHOT_WITHOUT_SOURCE,
    STOPPED_VM_STILL_BILLED,
    UNATTACHED_DISK,
    UNDERUSED_VM,
    UNUSED_PUBLIC_IP,
)
from app.checks.azure.pricing import BILLED_DAYS, HOURS_PER_MONTH, CostEstimate, unavailable
from app.checks.azure.storage import parse_date
from app.checks.azure.vm_sizing import (
    VmSize,
    current_size,
    fits,
    measured_usage,
    sizes_in,
    smaller_size,
)
from app.checks.engine.base import CheckContext, CheckFailedError, FindingDraft
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

VIRTUAL_MACHINE = "azure_vm"
MIN_SNAPSHOT_AGE_DAYS = 90
MIN_MONTHLY_SAVING = Decimal("1")
# Public price of a Standard load balancer with one to five rules, everywhere.
LOAD_BALANCER_HOUR = Decimal("0.025")


def _is_new(item: dict[str, Any]) -> bool:
    """Too recent for the bill of the last 30 days to show a full month."""
    created = parse_date(properties(item).get("timeCreated"))
    return created is not None and datetime.now(UTC) - created < timedelta(days=BILLED_DAYS)


@dataclass(frozen=True)
class _Candidate:
    item: dict[str, Any]
    details: dict[str, Any]


class _WasteCheck(AzureCheck):
    kind: str  # inventory kind
    method: str  # legacy detection
    resource_type: str
    rules: dict[str, Any] | None = None

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        session = self.session(context)
        items = await self.inventory(context).resources(self.caller(context), self.kind)
        if not items:
            return []
        orphans, failure = await legacy.run_legacy_scan(
            self.spec.id,
            session.scanner,
            self.method,
            (str(item["location"]) for item in items),
            self.rules,
        )
        known = {str(item["id"]).lower(): item for item in items}
        drafts: dict[str, FindingDraft] = {}
        for orphan in orphans:
            item = known.get(orphan.resource_id.lower())
            if item is None:
                continue  # deleted between the two readings
            try:
                draft = await self.confirm(context, _Candidate(item, orphan.resource_metadata))
            except CheckFailedError as exc:
                failure = failure or exc
                continue
            if draft is not None:
                drafts[draft.resource.resource_id] = draft
        found = list(drafts.values())
        if failure is not None:
            raise CheckFailedError(self.spec.id, failure.code, failure.detail, partial=found)
        return found

    async def confirm(self, context: CheckContext, found: _Candidate) -> FindingDraft | None:
        """The finding, or None when the legacy detection is wrong."""
        raise NotImplementedError

    async def monthly(
        self,
        context: CheckContext,
        item: dict[str, Any],
        list_price: Callable[[], Awaitable[CostEstimate]] | None = None,
    ) -> CostEstimate:
        """The bill first. The list price for a new or a not yet billed resource."""
        billed = await self.billed(context, item["id"])
        if billed.known and not _is_new(item):
            return billed
        estimate = await list_price() if list_price else billed
        return estimate if estimate.known or not billed.known else billed

    def draft(
        self,
        item: dict[str, Any],
        cost: CostEstimate,
        fix: FixGuidance,
        evidence: dict[str, Any],
        saving: Money | None = None,
    ) -> FindingDraft:
        return FindingDraft(
            resource=resource_ref(item, self.resource_type),
            monthly_cost=cost.money,
            monthly_saving=saving if saving is not None else cost.money,
            evidence={"source": self.method, **evidence, "cost": cost.basis},
            fix_guidance=fix,
        )


class UnattachedDisk(_WasteCheck):
    spec = UNATTACHED_DISK
    kind, method, resource_type = "disks", "scan_unattached_volumes", "azure_disk"
    required_actions = ("Microsoft.Compute/disks/read", "Microsoft.CostManagement/query/read")

    async def confirm(self, context: CheckContext, found: _Candidate) -> FindingDraft | None:
        disk, values = found.item, properties(found.item)
        if not legacy.disk_is_unattached(disk):
            return None
        region = str(disk["location"])
        cost = await self.monthly(
            context, disk, lambda: self.costs(context).disk_month(region, disk)
        )
        since = parse_date(values.get("LastOwnershipUpdateTime"))
        day = since.date().isoformat() if since else None
        return self.draft(
            disk,
            cost,
            guidance.unattached_disk(disk, context.account_identifier, day),
            {
                "disk_state": values["diskState"],
                "size_gb": values.get("diskSizeGB"),
                "sku": (disk.get("sku") or {}).get("name"),
                "unattached_since": day,
            },
        )


class UnusedPublicIp(_WasteCheck):
    spec = UNUSED_PUBLIC_IP
    kind, method, resource_type = "public_ips", "scan_unassigned_ips", "azure_public_ip"
    required_actions = (
        "Microsoft.Network/publicIPAddresses/read",
        "Microsoft.CostManagement/query/read",
    )

    async def confirm(self, context: CheckContext, found: _Candidate) -> FindingDraft | None:
        address, values = found.item, properties(found.item)
        allocation = str(values.get("publicIPAllocationMethod") or "")
        # A dynamic address attached to nothing does not exist yet: not billed.
        if not legacy.public_ip_is_unused(address) or allocation == "Dynamic":
            return None
        if values.get("publicIPAddressVersion") == "IPv6":
            return None  # free
        sku = str((address.get("sku") or {}).get("name") or "Basic")
        cost = await self.monthly(
            context,
            address,
            lambda: self.costs(context).public_ip_month(str(address["location"]), sku, allocation),
        )
        return self.draft(
            address,
            cost,
            guidance.unused_public_ip(address, context.account_identifier, values.get("ipAddress")),
            {"ip_address": values.get("ipAddress"), "sku": sku, "allocation": allocation},
        )


class SnapshotWithoutSource(_WasteCheck):
    spec = SNAPSHOT_WITHOUT_SOURCE
    kind, method, resource_type = "snapshots", "scan_orphaned_snapshots", "azure_snapshot"
    rules = {"min_age_days": MIN_SNAPSHOT_AGE_DAYS}
    required_actions = (
        "Microsoft.Compute/snapshots/read",
        "Microsoft.Compute/disks/read",
        "Microsoft.CostManagement/query/read",
    )

    async def confirm(self, context: CheckContext, found: _Candidate) -> FindingDraft | None:
        azure, inventory, snapshot = self.caller(context), self.inventory(context), found.item
        existing = {
            str(item["id"]).lower()
            for kind in ("disks", "snapshots")
            for item in await inventory.everything(azure, kind)
        }
        created = parse_date(properties(snapshot).get("timeCreated"))
        age = (datetime.now(UTC) - created).days if created else 0
        if age < MIN_SNAPSHOT_AGE_DAYS or not legacy.snapshot_source_is_gone(
            snapshot, azure.session.scope, existing
        ):
            return None
        # Billed on the space really used, which Azure does not publish: no
        # list price can replace the bill.
        cost = await self.monthly(context, snapshot)
        return self.draft(
            snapshot,
            cost,
            guidance.snapshot_without_source(snapshot, context.account_identifier, age),
            {
                "age_days": age,
                "size_gb": properties(snapshot).get("diskSizeGB"),
                "source": properties(snapshot)["creationData"]["sourceResourceId"],
                "detected_by": self.method,
            },
        )


class LoadBalancerWithoutBackend(_WasteCheck):
    spec = LOAD_BALANCER_WITHOUT_BACKEND
    kind = "load_balancers"
    method = "scan_load_balancer_no_backend_instances"
    resource_type = "azure_load_balancer"
    required_actions = (
        "Microsoft.Network/loadBalancers/read",
        "Microsoft.CostManagement/query/read",
    )

    async def confirm(self, context: CheckContext, found: _Candidate) -> FindingDraft | None:
        balancer = found.item
        rules = legacy.billed_rules(balancer)
        sku = str((balancer.get("sku") or {}).get("name") or "Basic")
        # Without a rule, or with the old Basic SKU, it costs nothing.
        if not legacy.load_balancer_is_empty(balancer) or not rules or sku == "Basic":
            return None

        async def list_price() -> CostEstimate:
            if sku != "Standard" or rules > 5:
                return unavailable("USD", f"no simple list price for {sku} with {rules} rules")
            return CostEstimate(
                Money(LOAD_BALANCER_HOUR * HOURS_PER_MONTH, "USD").rounded(),
                {
                    "status": "estimated",
                    "method": "azure_public_price",
                    "unit_price_usd": str(LOAD_BALANCER_HOUR),
                    "quantity": str(HOURS_PER_MONTH),
                },
            )

        cost = await self.monthly(context, balancer, list_price)
        return self.draft(
            balancer,
            cost,
            guidance.load_balancer_without_backend(balancer, context.account_identifier),
            {"sku": sku, "rules": rules, "backends": 0},
        )


def _pays_windows(vm: dict[str, Any]) -> bool:
    values = properties(vm)
    system = ((values.get("storageProfile") or {}).get("osDisk") or {}).get("osType")
    # "Windows_Server": the customer brings its own licence (Hybrid Benefit).
    return bool(system == "Windows" and values.get("licenseType") in (None, "", "None"))


class StoppedVmStillBilled(_WasteCheck):
    spec = STOPPED_VM_STILL_BILLED
    kind, method = "virtual_machines", "scan_stopped_not_deallocated_vms"
    resource_type = VIRTUAL_MACHINE
    # Azure gives no date for the stop. It bills from the first minute anyway.
    rules = {"min_stopped_days": 0}
    required_actions = (
        "Microsoft.Compute/virtualMachines/read",
        "Microsoft.Compute/virtualMachines/instanceView/read",
        "Microsoft.CostManagement/query/read",
    )

    async def confirm(self, context: CheckContext, found: _Candidate) -> FindingDraft | None:
        vm = found.item
        size = str(properties(vm)["hardwareProfile"]["vmSize"])
        cost = await self.monthly(
            context,
            vm,
            lambda: self.costs(context).vm_month(str(vm["location"]), size, _pays_windows(vm)),
        )
        return self.draft(
            vm,
            cost,
            guidance.stopped_vm(vm, context.account_identifier),
            {"power_state": "stopped", "size": size},
        )


class UnderusedVm(_WasteCheck):
    spec = UNDERUSED_VM
    kind, method = "virtual_machines", "scan_underutilized_vms"
    resource_type = VIRTUAL_MACHINE
    required_actions = (
        "Microsoft.Compute/virtualMachines/read",
        "Microsoft.Compute/virtualMachines/instanceView/read",
        "Microsoft.Compute/skus/read",
        "Microsoft.Insights/metrics/read",
        "Microsoft.CostManagement/query/read",
    )

    async def _sizes(self, context: CheckContext, region: str) -> dict[str, VmSize]:
        key = f"azure.vm_sizes.{region}"
        if key not in context.shared:
            context.shared[key] = await sizes_in(self.caller(context), region)
        sizes: dict[str, VmSize] = context.shared[key]
        return sizes

    async def confirm(self, context: CheckContext, found: _Candidate) -> FindingDraft | None:
        vm, region = found.item, str(found.item["location"])
        size_name = str(properties(vm)["hardwareProfile"]["vmSize"])
        sizes = await self._sizes(context, region)
        now, new = current_size(size_name, sizes), smaller_size(size_name, sizes, vm)
        if now is None or new is None:
            return None
        # The scanner's "peak" is an average of peaks: measured again here.
        usage = await measured_usage(self.caller(context), vm["id"])
        if usage is None or not fits(usage, now, new):
            return None

        book, windows = self.costs(context), _pays_windows(vm)
        price_now = await book.vm_month(region, now.name, windows)
        price_new = await book.vm_month(region, new.name, windows)
        if not price_now.known or not price_new.known or price_now.money.amount <= 0:
            return None  # no saving can be proven
        cost = await self.monthly(context, vm, lambda: book.vm_month(region, now.name, windows))
        # The share saved comes from the list prices, the amount from the bill:
        # discounts already granted are not promised twice.
        share = 1 - price_new.money.amount / price_now.money.amount
        saving = Money(cost.money.amount * share, cost.money.currency).rounded()
        if saving.amount < MIN_MONTHLY_SAVING:
            return None
        return self.draft(
            vm,
            cost,
            guidance.underused_vm(vm, context.account_identifier, now, new, usage),
            {
                "current_size": now.name,
                "recommended_size": new.name,
                "average_cpu_percent": usage.average_cpu,
                "peak_cpu_percent": usage.peak_cpu,
                "lowest_free_memory_gb": usage.lowest_free_memory_gb,
                "measured_hours": usage.hours,
                "saving_share": str(share.quantize(Decimal("0.01"))),
            },
            saving,
        )
