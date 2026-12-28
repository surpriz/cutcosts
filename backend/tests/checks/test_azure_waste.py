"""AZ-14 to AZ-20: legacy candidates confirmed, priced on the bill."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock

import pytest
from azure.mgmt.compute.models import Disk

from app.checks.azure.commitments import MissingReservation
from app.checks.azure.waste import (
    LoadBalancerWithoutBackend,
    SnapshotWithoutSource,
    StoppedVmStillBilled,
    UnattachedDisk,
    UnderusedVm,
    UnusedPublicIp,
)
from app.checks.engine.base import CheckFailedError, FindingDraft
from app.domain.money import Money
from app.providers.azure import AzureProvider
from tests.checks.azure_fakes import SCOPE, FakeAzure, FakeScanner, bill, error, resource

DISKS, SNAPSHOTS, VMS = (
    "Microsoft.Compute/disks",
    "Microsoft.Compute/snapshots",
    "Microsoft.Compute/virtualMachines",
)
IPS, LBS = "Microsoft.Network/publicIPAddresses", "Microsoft.Network/loadBalancers"
COSTS = "Microsoft.CostManagement/query"


def ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def eur(value: str) -> Money:
    return Money(Decimal(value), "EUR")


def usd(value: str) -> Money:
    return Money(Decimal(value), "USD")


# --- AZ-14 -------------------------------------------------------------------


def disk(name: str = "data", state: str = "Unattached", **fields: Any) -> dict[str, Any]:
    values = {"diskSizeGB": 128, "timeCreated": ago(200), "LastOwnershipUpdateTime": ago(60)}
    return resource(
        DISKS, name, sku={"name": "Premium_LRS"}, diskState=state, **{**values, **fields}
    )


async def _disks(*items: dict[str, Any], **amounts: float) -> list[FindingDraft]:
    azure = FakeAzure().provide(DISKS, list(items))
    azure.provide(COSTS, bill({i["id"]: amounts[i["name"]] for i in items if i["name"] in amounts}))
    azure.on("prices", {"Items": [{"retailPrice": 21.68, "tierMinimumUnits": 0}]})
    scanner = FakeScanner(scan_unattached_volumes=list(items))
    return await UnattachedDisk().run(azure.context(scanner=scanner))


async def test_az14_cost_is_the_bill_not_the_legacy_estimate() -> None:
    [draft] = await _disks(disk(), data=17.4)
    assert draft.monthly_cost == draft.monthly_saving == eur("17.40")
    assert draft.evidence["cost"]["status"] == "billed"
    assert "az disk delete --name data --resource-group rg-app" in draft.fix_guidance.cli


async def test_az14_list_price_when_the_bill_says_nothing_or_too_little() -> None:
    [unbilled] = await _disks(disk())
    [new] = await _disks(disk(timeCreated=ago(12), LastOwnershipUpdateTime=ago(12)), data=3.0)
    for draft in (unbilled, new):
        assert draft.monthly_cost == usd("21.68")
        assert draft.evidence["cost"]["status"] == "estimated"


@pytest.mark.parametrize(
    "item",
    [
        disk(state="Reserved"),
        disk(managedBy="/vm"),
        disk(LastOwnershipUpdateTime=ago(2)),
        disk("web-ASRReplica"),
    ],
    ids=["deallocated-machine", "owned", "just-detached", "site-recovery"],
)
async def test_az14_a_disk_that_may_be_needed_is_never_reported(item: dict[str, Any]) -> None:
    assert await _disks(item, data=17.4) == []


# --- AZ-15 -------------------------------------------------------------------


def address(allocation: str = "Static", **fields: Any) -> dict[str, Any]:
    values = {"publicIPAllocationMethod": allocation, "ipAddress": "20.1.2.3", **fields}
    return resource(IPS, "ip1", sku={"name": "Standard"}, **values)


async def _addresses(item: dict[str, Any]) -> list[FindingDraft]:
    azure = FakeAzure().provide(IPS, [item])
    azure.on("prices", {"Items": [{"retailPrice": 0.005, "tierMinimumUnits": 0}]})
    scanner = FakeScanner(scan_unassigned_ips=[item])
    return await UnusedPublicIp().run(azure.context(scanner=scanner))


async def test_az15_unused_address() -> None:
    [draft] = await _addresses(address())
    assert draft.monthly_saving == usd("3.65")
    assert "20.1.2.3" in draft.fix_guidance.summary_en


@pytest.mark.parametrize(
    "item",
    [address(natGateway={"id": "/nat"}), address(publicIPPrefix={"id": "/p"}), address("Dynamic")],
    ids=["nat-gateway", "prefix", "dynamic-is-free"],
)
async def test_az15_used_or_free_address_is_clean(item: dict[str, Any]) -> None:
    assert await _addresses(item) == []


# --- AZ-16 -------------------------------------------------------------------


async def _snapshots(source: str, age: int = 200, group: str = "rg-app") -> list[FindingDraft]:
    item = resource(
        SNAPSHOTS,
        "old",
        group=group,
        timeCreated=ago(age),
        creationData={"sourceResourceId": source},
    )
    azure = FakeAzure().provide(SNAPSHOTS, [item]).provide(DISKS, [disk("alive")])
    azure.provide(COSTS, bill({item["id"]: 4.2}))
    scanner = FakeScanner(scan_orphaned_snapshots=[item])
    return await SnapshotWithoutSource().run(azure.context(scanner=scanner))


GONE = f"{SCOPE}/resourceGroups/rg-app/providers/Microsoft.Compute/disks/gone"


async def test_az16_source_deleted() -> None:
    [draft] = await _snapshots(GONE)
    assert draft.monthly_saving == eur("4.20")
    assert draft.fix_guidance.prerequisites


async def test_az16_source_alive_elsewhere_or_managed_by_backup_is_clean() -> None:
    assert await _snapshots(disk("alive")["id"].upper()) == []
    assert await _snapshots(GONE.replace("11111111", "99999999")) == []
    assert await _snapshots(GONE, age=30) == []
    assert await _snapshots(GONE, group="AzureBackupRG_westeurope_1") == []


# --- AZ-17 -------------------------------------------------------------------


async def _balancers(sku: str = "Standard", rules: int = 1, **fields: Any) -> list[FindingDraft]:
    item = resource(LBS, "lb1", sku={"name": sku}, loadBalancingRules=[{}] * rules, **fields)
    azure = FakeAzure().provide(LBS, [item])
    scanner = FakeScanner(scan_load_balancer_no_backend_instances=[item])
    return await LoadBalancerWithoutBackend().run(azure.context(scanner=scanner))


async def test_az17_empty_load_balancer() -> None:
    [draft] = await _balancers()
    assert draft.monthly_saving == usd("18.25")
    assert "age_days" not in draft.evidence


async def test_az17_used_free_or_aks_load_balancer_is_clean() -> None:
    nat = [{"properties": {"backendIPConfiguration": {"id": "/nic"}}}]
    assert await _balancers(inboundNatRules=nat) == []
    assert await _balancers(rules=0) == []
    assert await _balancers(sku="Basic") == []
    assert await _balancers(group="MC_rg_aks_westeurope") == []


# --- AZ-18, AZ-19: virtual machines -----------------------------------------


def vm(size: str = "Standard_D4s_v4", **fields: Any) -> dict[str, Any]:
    return resource(VMS, "app1", hardwareProfile={"vmSize": size}, timeCreated=ago(300), **fields)


async def test_az18_stopped_vm_costs_its_bill() -> None:
    machine = vm()
    azure = FakeAzure().provide(VMS, [machine]).provide(COSTS, bill({machine["id"]: 140.16}))
    scanner = FakeScanner(scan_stopped_not_deallocated_vms=[machine])
    [draft] = await StoppedVmStillBilled().run(azure.context(scanner=scanner))
    assert draft.monthly_saving == eur("140.16")
    assert "az vm deallocate" in draft.fix_guidance.cli and draft.fix_guidance.reversible
    # Azure gives no stop date: with the default 7 days, nothing would ever show.
    assert scanner.calls == [
        ("scan_stopped_not_deallocated_vms", "westeurope", {"min_stopped_days": 0})
    ]


async def test_az18_running_vm_is_clean() -> None:
    azure = FakeAzure().provide(VMS, [vm()])
    assert await StoppedVmStillBilled().run(azure.context(scanner=FakeScanner())) == []


def _sku(name: str, vcpus: int, memory: int, **extra: Any) -> dict[str, Any]:
    values = {"vCPUs": vcpus, "MemoryGB": memory, "MaxDataDiskCount": 8, "MaxNetworkInterfaces": 2}
    capabilities = [{"name": k, "value": str(v)} for k, v in values.items()]
    return {"resourceType": "virtualMachines", "name": name, "capabilities": capabilities, **extra}


SIZES = [
    _sku("Standard_D4s_v4", 4, 16),
    _sku("Standard_D2s_v4", 2, 8),
    _sku("Standard_D2s_v2", 2, 7),
    _sku("Standard_D2_v4", 2, 8),
]


def _series(metric: str, hours: int, **values: float) -> dict[str, Any]:
    return {"name": {"value": metric}, "timeseries": [{"data": [values] * hours}]}


async def _underused(
    peak: float = 30,
    hours: int = 700,
    free_gb: float | None = None,
    sizes: list[dict[str, Any]] = SIZES,
    machine: dict[str, Any] | None = None,
) -> list[FindingDraft]:
    machine = machine or vm()
    metrics = [_series("Percentage CPU", hours, average=8.0, maximum=peak)]
    if free_gb is not None:
        metrics.append(_series("Available Memory Bytes", hours, minimum=free_gb * 1024**3))

    def prices(request: Any) -> dict[str, Any]:
        price = 0.24 if "D4s" in str(request.url) else 0.12
        product = {"productName": "Virtual Machines DSv4 Series", "tierMinimumUnits": 0}
        windows = {**product, "productName": "Virtual Machines DSv4 Series Windows"}
        return {
            "Items": [
                {**product, "skuName": "D v4", "retailPrice": price},
                {**product, "skuName": "D v4 Spot", "retailPrice": 0.01},
                {**windows, "skuName": "D v4", "retailPrice": price * 2},
            ]
        }

    azure = FakeAzure().provide(VMS, [machine]).provide("Microsoft.Compute/skus", sizes)
    azure.on(f"{machine['id']}/providers/Microsoft.Insights/metrics", metrics)
    azure.provide(COSTS, bill({machine["id"]: 100.0})).on("prices", prices)
    scanner = FakeScanner(scan_underutilized_vms=[machine])
    return await UnderusedVm().run(azure.context(scanner=scanner))


async def test_az19_half_size_of_the_same_series() -> None:
    [draft] = await _underused()
    assert draft.evidence["recommended_size"] == "Standard_D2s_v4"
    assert (draft.monthly_cost, draft.monthly_saving) == (eur("100.00"), eur("50.00"))
    assert any("Memory use is not measured" in p for p in draft.fix_guidance.prerequisites)


@pytest.mark.parametrize(
    "values",
    [
        {"peak": 60},
        {"hours": 100},
        {"free_gb": 4},
        {"sizes": SIZES[:1] + SIZES[2:]},
        {"machine": vm(storageProfile={"dataDisks": [{}] * 9})},
        {"machine": vm("Standard_B1s")},
    ],
    ids=["busy-at-peak", "too-few-measures", "memory-used", "no-such-size", "disks", "unknown"],
)
async def test_az19_nothing_is_advised_without_proof(values: dict[str, Any]) -> None:
    assert await _underused(**values) == []


async def test_az19_measured_memory_that_fits() -> None:
    [draft] = await _underused(free_gb=12)
    assert not any("not measured" in p for p in draft.fix_guidance.prerequisites)


# --- failures of the legacy scanner -----------------------------------------


async def test_a_scan_that_missed_a_region_is_a_failure_with_partial_results() -> None:
    item = disk()
    azure = FakeAzure().provide(DISKS, [item]).provide(COSTS, bill({item["id"]: 5}))
    scanner = FakeScanner(scan_unattached_volumes=[item])
    scanner.failing.add("scan_unattached_volumes")
    with pytest.raises(CheckFailedError) as raised:
        await UnattachedDisk().run(azure.context(scanner=scanner))
    assert raised.value.code == "LegacyScanIncomplete"
    assert len(raised.value.partial) == 1

    # An older failure on the same scanner does not count against this run.
    scanner.failing.clear()
    assert len(await UnattachedDisk().run(azure.context(scanner=scanner))) == 1


@pytest.mark.parametrize(
    ("method", "client"),
    [
        ("scan_unattached_volumes", "azure.mgmt.compute.ComputeManagementClient"),
        ("scan_unassigned_ips", "azure.mgmt.network.NetworkManagementClient"),
        ("scan_orphaned_snapshots", "azure.mgmt.compute.ComputeManagementClient"),
        ("scan_load_balancer_no_backend_instances", "azure.mgmt.network.NetworkManagementClient"),
        ("scan_stopped_not_deallocated_vms", "azure.mgmt.compute.ComputeManagementClient"),
        ("scan_underutilized_vms", "azure.mgmt.compute.ComputeManagementClient"),
    ],
)
async def test_real_legacy_scans_record_their_failures(
    monkeypatch: pytest.MonkeyPatch, method: str, client: str
) -> None:
    monkeypatch.setattr(client, MagicMock(side_effect=RuntimeError("refused")))
    provider = AzureProvider("t", "c", "s", "sub")
    assert await getattr(provider, method)("westeurope") == []
    assert provider.incomplete_scans == {(method, "westeurope")}


async def test_the_disk_of_a_deallocated_machine_does_not_break_the_scan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Seen on a real subscription: a system disk has an ``os_type``, a plain string."""
    old = datetime.now(UTC) - timedelta(days=60)
    disks = [
        Disk(location="westeurope", os_type="Linux", disk_size_gb=30),
        Disk(location="westeurope", disk_size_gb=4),
    ]
    for number, (item, state) in enumerate(zip(disks, ("Reserved", "Unattached"), strict=True)):
        item.id, item.name = f"/disks/{number}", str(number)
        item.disk_state, item.time_created = state, old
    compute = MagicMock()
    compute.disks.list.return_value = disks
    monkeypatch.setattr("azure.mgmt.compute.ComputeManagementClient", lambda *_: compute)
    provider = AzureProvider("t", "c", "s", "sub")
    assert len(await provider.scan_unattached_volumes("westeurope")) == 2
    assert provider.incomplete_scans == set()


async def test_a_vm_whose_metrics_fail_is_not_an_idle_vm(monkeypatch: pytest.MonkeyPatch) -> None:
    machine = MagicMock(id=vm()["id"], location="westeurope")
    machine.name = "app1"
    compute = MagicMock()
    compute.virtual_machines.list_all.return_value = [machine]
    running = MagicMock(code="PowerState/running")
    compute.virtual_machines.instance_view.return_value.statuses = [running]
    monkeypatch.setattr("azure.mgmt.compute.ComputeManagementClient", lambda *_: compute)
    monkeypatch.setattr("azure.monitor.query.MetricsQueryClient", MagicMock(side_effect=OSError))
    provider = AzureProvider("t", "c", "s", "sub")
    assert await provider.scan_underutilized_vms("westeurope") == []
    assert ("scan_underutilized_vms", "westeurope") in provider.incomplete_scans


# --- AZ-20 -------------------------------------------------------------------

VM_RESERVATION = "84b1a508-fc21-49da-979e-96894f1665df"


def _offer(kind: str = VM_RESERVATION, **details: str) -> dict[str, Any]:
    values = {
        "annualSavingsAmount": "1200",
        "savingsCurrency": "EUR",
        "term": "P1Y",
        "lookbackPeriod": "30",
        "displaySKU": "Standard_D4s_v4",
        "displayQty": "2",
        "region": "westeurope",
        **details,
    }
    return {"properties": {"recommendationTypeId": kind, "extendedProperties": values}}


async def _reservations(*offers: dict[str, Any]) -> list[FindingDraft]:
    azure = FakeAzure().provide("Microsoft.Advisor/recommendations", list(offers))
    return await MissingReservation().run(azure.context())


async def test_az20_one_year_offer_counted_once() -> None:
    [draft] = await _reservations(
        _offer(lookbackPeriod="7", annualSavingsAmount="9999"),
        _offer(),
        _offer(term="P3Y", annualSavingsAmount="5000"),
    )
    assert draft.monthly_saving == eur("100.00")
    assert draft.fix_guidance.reversible is False


async def test_az20_other_advice_is_ignored_and_a_missing_amount_fails() -> None:
    assert await _reservations(_offer(kind="e10b1381-5f0a-47ff-8c7b-37bd13d7c974")) == []
    assert await _reservations() == []
    broken = _offer()
    del broken["properties"]["extendedProperties"]["annualSavingsAmount"]
    with pytest.raises(CheckFailedError, match="UnreadableAmount"):
        await _reservations(broken)


async def test_a_refused_bill_never_fails_a_control() -> None:
    item = disk()
    azure = FakeAzure().provide(DISKS, [item]).provide(COSTS, error(403, "AuthorizationFailed"))
    azure.on("prices", error(500, "Down"))
    scanner = FakeScanner(scan_unattached_volumes=[item])
    [draft] = await UnattachedDisk().run(azure.context(scanner=scanner))
    assert draft.monthly_cost.amount == 0
    assert draft.evidence["cost"]["status"] == "unavailable"
