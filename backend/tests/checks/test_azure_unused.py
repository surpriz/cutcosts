"""AZ-21 to AZ-28: a case to report, and every reason not to."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.checks.azure.common import AzureCheck
from app.checks.azure.cosmos import OversizedCosmosContainer, smaller_throughput
from app.checks.azure.unused import (
    DeallocatedVmWithDisks,
    EmptyAppServicePlan,
    GatewayWithoutBackend,
    IdleNetworkGateway,
    IdleSqlDatabase,
    UnusedNatGateway,
    UnusedRedis,
)
from app.checks.engine.base import CheckFailedError, FindingDraft
from app.domain.money import Money
from tests.checks.azure_fakes import SCOPE, FakeAzure, bill, error, resource

COSTS = "Microsoft.CostManagement/query"
PLANS, NATS = "Microsoft.Web/serverfarms", "Microsoft.Network/natGateways"
VMS, DISKS = "Microsoft.Compute/virtualMachines", "Microsoft.Compute/disks"
APP_GATEWAYS = "Microsoft.Network/applicationGateways"
NETWORK_GATEWAYS = "Microsoft.Network/virtualNetworkGateways"
SQL, REDIS = "Microsoft.Sql/servers", "Microsoft.Cache/redis"
COSMOS = "Microsoft.DocumentDB/databaseAccounts"
MONTH = 24 * 30


def ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def eur(value: str) -> Money:
    return Money(Decimal(value), "EUR")


def metrics(azure: FakeAzure, item: dict[str, Any], **values: float | tuple[float, int]) -> None:
    """``name=value`` for the whole month, or ``name=(value, hours)``."""

    def answer(request: httpx.Request) -> dict[str, Any]:
        field = request.url.params["aggregation"].lower()
        series = []
        for name in request.url.params["metricnames"].split(","):
            value = values.get(name)
            if value is not None:
                amount, hours = value if isinstance(value, tuple) else (value, MONTH)
                data = [{field: amount}] * hours
                series.append({"name": {"value": name}, "timeseries": [{"data": data}]})
        return {"value": series}

    azure.on(f"{item['id']}/providers/Microsoft.Insights/metrics", answer)


async def one(check: AzureCheck, azure: FakeAzure, item: dict[str, Any], cost: float) -> Any:
    azure.provide(COSTS, bill({item["id"]: cost}))
    [draft] = await check.run(azure.context())
    assert draft.monthly_saving == draft.monthly_cost == eur(f"{cost:.2f}")
    assert draft.fix_guidance.reversible is False and draft.fix_guidance.prerequisites
    assert draft.fix_guidance.iac.terraform and draft.fix_guidance.iac.bicep
    return draft


# --- AZ-21 -------------------------------------------------------------------


def plan(tier: str = "PremiumV3", apps: int | None = 0) -> dict[str, Any]:
    return resource(PLANS, "plan1", sku={"name": "P1v3", "tier": tier}, numberOfSites=apps)


async def test_az21_empty_plan() -> None:
    item = plan()
    azure = FakeAzure().provide(PLANS, [item]).on(f"{item['id']}/sites", [])
    draft = await one(EmptyAppServicePlan(), azure, item, 112.4)
    assert (
        "az appservice plan delete --name plan1 --resource-group rg-app" in draft.fix_guidance.cli
    )


async def test_az21_used_or_free_plan_is_clean() -> None:
    for item in (plan(apps=2), plan(tier="Dynamic"), plan(tier="FlexConsumption"), plan("Free")):
        assert await EmptyAppServicePlan().run(FakeAzure().provide(PLANS, [item]).context()) == []
    # The counter is missing, an app is there.
    item = plan(apps=None)
    azure = FakeAzure().provide(PLANS, [item]).on(f"{item['id']}/sites", [{"name": "app"}])
    assert await EmptyAppServicePlan().run(azure.context()) == []


# --- AZ-22 -------------------------------------------------------------------


def machine(*disks: dict[str, Any], **fields: Any) -> dict[str, Any]:
    system, *data = ({"managedDisk": {"id": disk["id"].upper()}} for disk in disks)
    return resource(VMS, "old", storageProfile={"osDisk": system, "dataDisks": data}, **fields)


def held(name: str, days: int = 45, state: str = "Reserved") -> dict[str, Any]:
    sku = {"name": "Premium_LRS"}
    return resource(
        DISKS, name, sku=sku, diskState=state, diskSizeGB=128, LastOwnershipUpdateTime=ago(days)
    )


async def _off(vm: dict[str, Any], *disks: dict[str, Any], **amounts: float) -> list[FindingDraft]:
    azure = FakeAzure().provide(VMS, [vm]).provide(DISKS, list(disks))
    azure.provide(COSTS, bill({d["id"]: amounts[d["name"]] for d in disks if d["name"] in amounts}))
    azure.on("prices", {"Items": [{"retailPrice": 20, "tierMinimumUnits": 0}]})
    return await DeallocatedVmWithDisks().run(azure.context())


async def test_az22_machine_off_for_a_month_costs_its_disks() -> None:
    disks = held("os"), held("data")
    [draft] = await _off(machine(*disks), *disks, os=17.5, data=30)
    assert draft.monthly_saving == eur("47.50")
    assert "az vm delete --name old" in draft.fix_guidance.cli
    assert draft.fix_guidance.cli.count("/disks/") == 2
    assert sum("az snapshot create" in step for step in draft.fix_guidance.prerequisites) == 2


async def test_az22_list_prices_are_never_added_to_a_bill() -> None:
    disks = held("os"), held("data")
    [draft] = await _off(machine(*disks), *disks, os=17.5)
    assert draft.monthly_saving == Money(Decimal("40"), "USD")


async def test_az22_running_recent_or_managed_machine_is_clean() -> None:
    running, recent = held("os", state="Attached"), held("os", days=12)
    assert await _off(machine(running), running, os=17) == []
    assert await _off(machine(recent), recent, os=17) == []
    scaled = held("os")
    assert await _off(machine(scaled, virtualMachineScaleSet={"id": "x"}), scaled, os=17) == []
    assert await _off(machine(held("os"))) == []  # disk not visible


# --- AZ-23 -------------------------------------------------------------------


async def test_az23_nat_gateway_without_subnet_or_without_a_packet() -> None:
    alone = resource(NATS, "nat")
    draft = await one(UnusedNatGateway(), FakeAzure().provide(NATS, [alone]), alone, 32.85)
    assert draft.fix_guidance.downtime_risk == "none"

    silent = resource(NATS, "nat", subnets=[{"id": "s"}])
    azure = FakeAzure().provide(NATS, [silent])
    metrics(azure, silent, DatapathAvailability=100, PacketCount=0)
    draft = await one(UnusedNatGateway(), azure, silent, 32.85)
    assert "natGateway" in draft.fix_guidance.prerequisites[0]


async def test_az23_used_or_not_watched_long_enough_is_clean() -> None:
    item = resource(NATS, "nat", subnets=[{"id": "s"}])
    for values in (
        {"DatapathAvailability": 100, "PacketCount": (5, 1)},
        {"DatapathAvailability": (100, 200), "PacketCount": 0},
        {},
    ):
        azure = FakeAzure().provide(NATS, [item])
        metrics(azure, item, **values)
        assert await UnusedNatGateway().run(azure.context()) == []


# --- AZ-24 -------------------------------------------------------------------


def app_gateway(**fields: Any) -> dict[str, Any]:
    pools = [{"name": "p", "properties": {"backendAddresses": []}}]
    values = {"backendAddressPools": pools, "operationalState": "Running", **fields}
    return resource(APP_GATEWAYS, "agw", **values)


async def test_az24_gateway_without_backend() -> None:
    item = app_gateway(sku={"name": "WAF_v2"})
    draft = await one(
        GatewayWithoutBackend(), FakeAzure().provide(APP_GATEWAYS, [item]), item, 262.8
    )
    assert "application-gateway show" in draft.fix_guidance.prerequisites[1]


async def test_az24_gateway_in_use_is_clean() -> None:
    server = [{"properties": {"backendAddresses": [{"fqdn": "app.example"}]}}]
    network_card = [{"properties": {"backendIPConfigurations": [{"id": "nic"}]}}]
    to_https = [{"properties": {"redirectConfiguration": {"id": "r"}}}]
    path = [{"properties": {"pathRules": to_https}}]
    default = [{"properties": {"defaultRedirectConfiguration": {"id": "r"}}}]
    for item in (
        app_gateway(backendAddressPools=server),
        app_gateway(backendAddressPools=network_card),
        app_gateway(requestRoutingRules=to_https),
        app_gateway(urlPathMaps=path),
        app_gateway(urlPathMaps=default),
        app_gateway(operationalState="Stopped"),
        app_gateway(tags={"managed-by-k8s-ingress": "1"}),
    ):
        azure = FakeAzure().provide(APP_GATEWAYS, [item])
        assert await GatewayWithoutBackend().run(azure.context()) == []


# --- AZ-25 -------------------------------------------------------------------


def network(
    *states: str, kind: str = "Vpn", measured: dict[str, Any] | None = None, **fields: Any
) -> tuple[FakeAzure, dict[str, Any]]:
    item = resource(NETWORK_GATEWAYS, "gw", gatewayType=kind, **fields)
    azure = FakeAzure().on(f"{SCOPE}/resources", [{"id": item["id"]}]).on(item["id"], item)
    links = [{"properties": {"connectionStatus": state}} for state in states]
    azure.on(f"{item['id']}/connections", links)
    metrics(azure, item, **(measured or {}))
    return azure, item


async def test_az25_gateway_that_links_nothing() -> None:
    azure, item = network()
    await one(IdleNetworkGateway(), azure, item, 138.7)
    azure, item = network("NotConnected", measured={"AverageBandwidth": 0})
    await one(IdleNetworkGateway(), azure, item, 138.7)
    azure, item = network(
        "Unknown", kind="ExpressRoute", measured={"ExpressRouteGatewayBitsPerSecond": 0}
    )
    await one(IdleNetworkGateway(), azure, item, 138.7)


async def test_az25_gateway_in_use_or_in_reserve_is_clean() -> None:
    users = {"vpnClientConfiguration": {"vpnClientProtocols": ["OpenVPN"]}}
    quiet = {"AverageBandwidth": 0}
    for azure, _ in (
        network("NotConnected", "Connected", measured=quiet),  # a backup line carries nothing
        network("NotConnected", measured={"AverageBandwidth": 12}),
        network("NotConnected"),  # nothing measured: nothing proven
        network(measured={**quiet, "P2SConnectionCount": (1, 3)}, **users),
        network(measured={**quiet, "P2SBandwidth": (9, 1)}, **users),
        network(kind="LocalGateway"),
    ):
        assert await IdleNetworkGateway().run(azure.context()) == []


# --- AZ-26 -------------------------------------------------------------------

IDLE = {"cpu_percent": 0.4, "connection_successful": 0, "sessions_count": 0}


def database(measured: dict[str, Any], **fields: Any) -> tuple[FakeAzure, dict[str, Any]]:
    server = resource(SQL, "sql1")
    values = {"status": "Online", "creationDate": ago(200), **fields}
    item = resource(SQL, "crm", sku={"name": "GP_Gen5", "tier": "GeneralPurpose"}, **values)
    item["id"] = f"{server['id']}/databases/crm"
    master = {**item, "id": f"{server['id']}/databases/master", "name": "master"}
    azure = FakeAzure().provide(SQL, [server]).on(f"{server['id']}/databases", [master, item])
    metrics(azure, item, **measured)
    return azure, item


async def test_az26_database_nobody_uses() -> None:
    azure, item = database(IDLE)
    draft = await one(IdleSqlDatabase(), azure, item, 370.1)
    assert "az sql db delete --name crm --server sql1 --resource-group rg-app" in (
        draft.fix_guidance.cli
    )
    # Azure sends no point at all for connections that never happen.
    azure, item = database({"cpu_percent": 0.4})
    await one(IdleSqlDatabase(), azure, item, 370.1)


async def test_az26_database_in_use_or_waiting_is_clean() -> None:
    for azure, _ in (
        database({**IDLE, "connection_successful": (1, 1)}),
        database({**IDLE, "sessions_count": 1}),  # opened long ago, still there
        database({**IDLE, "cpu_percent": 30}),
        database({**IDLE, "cpu_percent": (0.4, 100)}),
        database(IDLE, status="Paused"),
        database(IDLE, elasticPoolId="pool"),
        database(IDLE, secondaryType="Geo"),
        database(IDLE, creationDate=ago(10)),
    ):
        assert await IdleSqlDatabase().run(azure.context()) == []


async def test_metrics_that_cannot_be_read_fail_the_control_and_keep_the_rest() -> None:
    first, second = resource(NATS, "a", subnets=[{"id": "s"}]), resource(NATS, "b")
    azure = FakeAzure().provide(NATS, [first, second])
    refused = error(403, "AuthorizationFailed")
    azure.on(f"{first['id']}/providers/Microsoft.Insights/metrics", refused)
    with pytest.raises(CheckFailedError) as raised:
        await UnusedNatGateway().run(azure.context())
    assert raised.value.code == "AuthorizationFailed"
    assert [draft.resource.name for draft in raised.value.partial] == ["b"]


# --- AZ-27 -------------------------------------------------------------------


def cache(measured: dict[str, Any], **fields: Any) -> tuple[FakeAzure, dict[str, Any]]:
    item = resource(REDIS, "cache1", **fields)
    azure = FakeAzure().provide(REDIS, [item])
    metrics(azure, item, **measured)
    return azure, item


async def test_az27_empty_cache_nobody_asks() -> None:
    azure, item = cache({"connectedclients": 2, "totalkeys": 0, "cachehits": 0})
    await one(UnusedRedis(), azure, item, 91.25)


async def test_az27_used_cache_is_clean() -> None:
    quiet = {"connectedclients": 2, "totalkeys": 0}
    for azure, _ in (
        cache({**quiet, "getcommands": (1, 1)}),
        cache({**quiet, "totalkeys": (4, 1)}),
        cache({**quiet, "connectedclients": 60}),  # messages, no key
        cache({"connectedclients": (2, 50)}),
        cache({}),
        cache(quiet, linkedServers=[{"id": "x"}]),
    ):
        assert await UnusedRedis().run(azure.context()) == []


# --- AZ-28 -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "peak", "minimum", "expected"),
    [
        (4000, 10, 400, 600),  # 400 used, at most 70 % of the new size
        (4000, 0, 400, 400),
        (4000, 10, 1500, 1500),  # Azure refuses less than its own minimum
        (4000, 40, 400, None),
        (1000, 100, 400, None),
        (800, 5, 400, 400),
    ],
)
def test_smaller_throughput(current: int, peak: float, minimum: int, expected: int | None) -> None:
    assert smaller_throughput(current, peak, minimum) == expected


def cosmos(
    peak: Any = 10, throughput: dict[str, Any] | None = None, **fields: Any
) -> tuple[FakeAzure, dict[str, Any]]:
    places = [{"locationName": "West Europe"}, {"locationName": "North Europe"}]
    account = resource(COSMOS, "shop", tags={"env": "prod"}, locations=places, **fields)
    base = f"{account['id']}/sqlDatabases"
    container = {"id": f"{base}/db/containers/o'rders", "name": "o'rders"}
    azure = FakeAzure().provide(COSMOS, [account]).on(base, [{"id": f"{base}/db", "name": "db"}])
    azure.on(f"{base}/db/containers", [container])
    settings: Any = error(404, "NotFound")
    if throughput is None:
        throughput = {"throughput": 4000, "minimumThroughput": "400"}
    if throughput:
        settings = {"properties": {"resource": throughput}}
    azure.on(f"{container['id']}/throughputSettings/default", settings)
    azure.on("prices", {"Items": [{"retailPrice": 0.008, "tierMinimumUnits": 0}]})
    metrics(azure, account, NormalizedRUConsumption=peak)
    return azure, container


async def test_az28_saving_is_the_throughput_removed_in_every_region() -> None:
    azure, container = cosmos()
    [draft] = await OversizedCosmosContainer().run(azure.context())
    # 40 units of 100 RU/s, 0.008 USD an hour, 730 hours, two regions.
    assert draft.monthly_cost == Money(Decimal("467.20"), "USD")
    assert draft.monthly_saving == Money(Decimal("397.12"), "USD")  # 34 units less
    assert draft.resource.resource_id == container["id"].lower()
    assert (draft.resource.region, draft.resource.tags) == ("westeurope", {"env": "prod"})
    assert "--throughput 600" in draft.fix_guidance.cli and draft.fix_guidance.reversible
    asked = next(r for r in azure.requests if "$filter" in r.url.params and "metric" in r.url.path)
    assert asked.url.params["$filter"].endswith("CollectionName eq 'o''rders'")


async def test_az28_used_or_flexible_container_is_clean() -> None:
    for azure, _ in (
        cosmos(peak=60),
        cosmos(peak=(5, 100)),
        cosmos(throughput={"throughput": 4000, "autoscaleSettings": {"maxThroughput": 4000}}),
        cosmos(throughput={"throughput": 400}),
        cosmos(throughput={}),  # shared by the database
        cosmos(capabilities=[{"name": "EnableServerless"}]),
        cosmos(enableFreeTier=True),
        cosmos(enableMultipleWriteLocations=True),
    ):
        assert await OversizedCosmosContainer().run(azure.context()) == []


async def test_az28_without_a_price_there_is_no_saving_to_promise() -> None:
    azure, _ = cosmos()
    azure.on("prices", {"Items": []})
    [draft] = await OversizedCosmosContainer().run(azure.context())
    assert draft.monthly_saving.amount == 0
    assert draft.evidence["cost"]["status"] == "unavailable"
