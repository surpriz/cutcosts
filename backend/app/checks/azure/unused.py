"""AZ-21 to AZ-27: services that are paid for and serve nothing.

Default severity low for all: waste costs money, it opens no hole.

These replace detections of the legacy scanner (decision 43). Nothing of it is
used here: each control reads the configuration, then the measurements when the
configuration is not enough. A doubt is never reported, and a read that fails
makes the control fail instead of looking clean.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.checks.azure import fix_guidance as guidance
from app.checks.azure.common import AzureCheck, properties, resource_ref
from app.checks.azure.finops import (
    DEALLOCATED_VM_WITH_DISKS,
    EMPTY_APP_SERVICE_PLAN,
    GATEWAY_WITHOUT_BACKEND,
    IDLE_NETWORK_GATEWAY,
    IDLE_SQL_DATABASE,
    UNUSED_NAT_GATEWAY,
    UNUSED_REDIS,
)
from app.checks.azure.pricing import CostEstimate, unavailable
from app.checks.azure.storage import parse_date
from app.checks.azure.usage import DAYS, measured
from app.checks.engine.base import CheckContext, CheckFailedError, FindingDraft
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

COSTS_READ = "Microsoft.CostManagement/query/read"
METRICS_READ = "Microsoft.Insights/metrics/read"


@dataclass(frozen=True)
class Proof:
    """Why the resource is unused, and how to remove it."""

    fix: FixGuidance
    evidence: dict[str, Any]
    cost: CostEstimate | None = None  # when it is not the bill of the resource itself


class _UnusedCheck(AzureCheck):
    resource_type: str
    kind: str = ""  # inventory kind

    async def candidates(self, context: CheckContext) -> Iterable[dict[str, Any]]:
        return await self.inventory(context).resources(self.caller(context), self.kind)

    async def prove(self, context: CheckContext, item: dict[str, Any]) -> Proof | None:
        """The proof that nothing uses the resource, or None."""
        raise NotImplementedError

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        found: list[FindingDraft] = []
        failure: CheckFailedError | None = None
        for item in await self.candidates(context):
            try:
                proof = await self.prove(context, item)
            except CheckFailedError as exc:
                failure = failure or exc
                continue
            if proof is None:
                continue
            cost = proof.cost or await self.billed(context, item["id"])
            if cost.known and cost.money.amount <= 0:
                continue  # free offer: nothing to save
            found.append(
                FindingDraft(
                    resource=resource_ref(item, self.resource_type),
                    monthly_cost=cost.money,
                    monthly_saving=cost.money,
                    evidence={**proof.evidence, "cost": cost.basis},
                    fix_guidance=proof.fix,
                )
            )
        if failure is not None:
            raise CheckFailedError(self.spec.id, failure.code, failure.detail, partial=found)
        return found


def _sku(item: dict[str, Any], field: str = "name") -> str:
    return str((item.get("sku") or {}).get(field) or "")


class EmptyAppServicePlan(_UnusedCheck):
    spec = EMPTY_APP_SERVICE_PLAN
    kind, resource_type = "app_service_plans", "app_service_plan"
    required_actions = (
        "Microsoft.Web/serverfarms/read",
        "Microsoft.Web/serverfarms/sites/read",
        COSTS_READ,
    )
    # Billed per use, or not at all: an empty plan costs nothing.
    FREE_TIERS = frozenset({"free", "shared", "dynamic", "flexconsumption"})

    async def prove(self, context: CheckContext, item: dict[str, Any]) -> Proof | None:
        if _sku(item, "tier").lower() in self.FREE_TIERS or properties(item).get("numberOfSites"):
            return None
        # The counter of the list can be missing: the apps themselves decide.
        if await self.caller(context).require_list(f"{item['id']}/sites", "2023-12-01"):
            return None
        return Proof(
            guidance.empty_app_service_plan(item, context.account_identifier),
            {"sku": _sku(item), "instances": (item.get("sku") or {}).get("capacity"), "apps": 0},
        )


class DeallocatedVmWithDisks(_UnusedCheck):
    spec = DEALLOCATED_VM_WITH_DISKS
    kind, resource_type = "virtual_machines", "azure_vm"
    required_actions = (
        "Microsoft.Compute/virtualMachines/read",
        "Microsoft.Compute/disks/read",
        COSTS_READ,
    )
    MIN_DAYS = 30

    async def prove(self, context: CheckContext, item: dict[str, Any]) -> Proof | None:
        values = properties(item)
        if values.get("virtualMachineScaleSet"):
            return None  # started and stopped by its scale set
        storage = values.get("storageProfile") or {}
        wanted = [
            str((disk.get("managedDisk") or {}).get("id") or "").lower()
            for disk in (storage.get("osDisk") or {}, *(storage.get("dataDisks") or []))
        ]
        known = {
            str(disk["id"]).lower(): disk
            for disk in await self.inventory(context).everything(self.caller(context), "disks")
        }
        disks = [known[disk_id] for disk_id in wanted if disk_id in known]
        if not disks or len(disks) != len(wanted):
            return None  # disks outside of what we can see and price
        # "Reserved": held by a machine that is deallocated. The date is the last
        # time that changed, so the day the machine was turned off.
        system = properties(disks[0])
        since = parse_date(system.get("LastOwnershipUpdateTime"))
        if system.get("diskState") != "Reserved" or since is None:
            return None
        days = (datetime.now(UTC) - since).days
        if days < self.MIN_DAYS:
            return None
        return Proof(
            guidance.deallocated_vm(
                item, [str(disk["id"]) for disk in disks], context.account_identifier, days
            ),
            {"off_since": since.date().isoformat(), "days": days, "disks": len(disks)},
            await self._disks_cost(context, disks),
        )

    async def _disks_cost(self, context: CheckContext, disks: list[dict[str, Any]]) -> CostEstimate:
        """All on the bill, or all at the list price: never a mix of currencies."""
        billed = [await self.billed(context, disk["id"]) for disk in disks]
        if all(cost.known for cost in billed):
            return self._sum(billed)
        book = self.costs(context)
        listed = [await book.disk_month(str(disk["location"]), disk) for disk in disks]
        if all(cost.known for cost in listed):
            return self._sum(listed)
        return unavailable(context.billing_currency, "the cost of a disk is not known")

    @staticmethod
    def _sum(costs: list[CostEstimate]) -> CostEstimate:
        currencies = {cost.money.currency for cost in costs}
        if len(currencies) != 1:
            return unavailable(costs[0].money.currency, "disks billed in several currencies")
        total = sum((cost.money.amount for cost in costs), Decimal(0))
        return CostEstimate(
            Money(total, currencies.pop()), {**costs[0].basis, "disks_added": len(costs)}
        )


class UnusedNatGateway(_UnusedCheck):
    spec = UNUSED_NAT_GATEWAY
    kind, resource_type = "nat_gateways", "nat_gateway"
    required_actions = ("Microsoft.Network/natGateways/read", METRICS_READ, COSTS_READ)

    async def prove(self, context: CheckContext, item: dict[str, Any]) -> Proof | None:
        values = properties(item)
        subnets = len(values.get("subnets") or [])
        attached = bool(subnets or values.get("sourceVirtualNetwork"))
        if attached:
            usage = await measured(
                self.caller(context),
                item["id"],
                {"DatapathAvailability": "average", "PacketCount": "total"},
            )
            if not usage.watched("DatapathAvailability", "average") or usage.total("PacketCount"):
                return None
        return Proof(
            guidance.unused_nat_gateway(item, context.account_identifier, attached),
            {"subnets": subnets, "packets_30_days": 0 if attached else None},
        )


def _redirects(gateway: dict[str, Any]) -> bool:
    """A gateway can answer with redirects only: it needs no backend for that."""
    values = properties(gateway)
    rules = [properties(rule) for rule in values.get("requestRoutingRules") or []]
    for url_map in values.get("urlPathMaps") or []:
        paths = properties(url_map)
        rules += [{"redirectConfiguration": paths.get("defaultRedirectConfiguration")}]
        rules += [properties(rule) for rule in paths.get("pathRules") or []]
    return any(rule.get("redirectConfiguration") for rule in rules)


class GatewayWithoutBackend(_UnusedCheck):
    spec = GATEWAY_WITHOUT_BACKEND
    kind, resource_type = "application_gateways", "application_gateway"
    required_actions = ("Microsoft.Network/applicationGateways/read", COSTS_READ)

    async def prove(self, context: CheckContext, item: dict[str, Any]) -> Proof | None:
        values = properties(item)
        if values.get("operationalState") == "Stopped":
            return None  # a stopped gateway is not billed
        # AKS fills the backends of its gateway by itself.
        if any(str(tag).lower().startswith("managed-by-k8s") for tag in item.get("tags") or {}):
            return None
        pools = [properties(pool) for pool in values.get("backendAddressPools") or []]
        if _redirects(item) or any(
            pool.get("backendAddresses") or pool.get("backendIPConfigurations") for pool in pools
        ):
            return None
        sku = str((values.get("sku") or {}).get("name") or "")
        return Proof(
            guidance.gateway_without_backend(item, context.account_identifier),
            {"sku": sku, "backend_pools": len(pools), "backends": 0},
        )


class IdleNetworkGateway(_UnusedCheck):
    spec = IDLE_NETWORK_GATEWAY
    resource_type = "virtual_network_gateway"
    required_actions = (
        "Microsoft.Resources/subscriptions/resources/read",
        "Microsoft.Network/virtualNetworkGateways/read",
        "Microsoft.Network/virtualNetworkGateways/connections/read",
        METRICS_READ,
        COSTS_READ,
    )
    # Gateway type -> what it measures all the time, and what its users add.
    MEASURES: dict[str, tuple[str, dict[str, str]]] = {
        "Vpn": ("AverageBandwidth", {"P2SBandwidth": "average", "P2SConnectionCount": "total"}),
        "ExpressRoute": ("ExpressRouteGatewayBitsPerSecond", {}),
    }

    async def candidates(self, context: CheckContext) -> Iterable[dict[str, Any]]:
        # Azure only lists gateways one resource group at a time.
        azure = self.caller(context)
        listed = await azure.require_list(
            f"{azure.session.scope}/resources",
            "2021-04-01",
            **{"$filter": "resourceType eq 'Microsoft.Network/virtualNetworkGateways'"},
        )
        gateways = []
        for item in listed:
            if azure.session.in_scope(str(item["id"])):
                gateway = await azure.get(item["id"], "2024-05-01", absent=("ResourceNotFound",))
                if gateway is not None:
                    gateways.append(gateway)
        return gateways

    async def prove(self, context: CheckContext, item: dict[str, Any]) -> Proof | None:
        azure, values = self.caller(context), properties(item)
        kind = str(values.get("gatewayType") or "")
        if kind not in self.MEASURES:
            return None
        links = await azure.require_list(f"{item['id']}/connections", "2024-05-01")
        # A link that is up may be a backup line: silent on purpose.
        if any(properties(link).get("connectionStatus") == "Connected" for link in links):
            return None
        if links or values.get("vpnClientConfiguration"):
            always, others = self.MEASURES[kind]
            usage = await measured(azure, item["id"], {always: "average", **others})
            if not usage.watched(always, "average") or any(
                (usage.average(always), usage.average("P2SBandwidth"))
            ):
                return None
            if usage.total("P2SConnectionCount"):
                return None
        return Proof(
            guidance.idle_network_gateway(item, context.account_identifier),
            {
                "gateway_type": kind,
                "sku": str((values.get("sku") or {}).get("name") or ""),
                "connections": len(links),
                "connections_up": 0,
            },
        )


class IdleSqlDatabase(_UnusedCheck):
    spec = IDLE_SQL_DATABASE
    resource_type = "sql_database"
    required_actions = (
        "Microsoft.Sql/servers/read",
        "Microsoft.Sql/servers/databases/read",
        METRICS_READ,
        COSTS_READ,
    )
    # Azure's own upkeep (backups, statistics) uses a little processor time.
    MAX_IDLE_CPU = 5.0

    async def candidates(self, context: CheckContext) -> Iterable[dict[str, Any]]:
        azure = self.caller(context)
        databases: list[dict[str, Any]] = []
        for server in await self.inventory(context).resources(azure, "sql_servers"):
            databases += await azure.require_list(f"{server['id']}/databases", "2021-11-01")
        return databases

    async def prove(self, context: CheckContext, item: dict[str, Any]) -> Proof | None:
        values = properties(item)
        created = parse_date(values.get("creationDate"))
        if (
            str(item.get("name")).lower() == "master"
            or values.get("status") != "Online"  # a paused database only pays its storage
            or values.get("elasticPoolId")  # paid by its pool: deleting it saves nothing
            or values.get("secondaryType")  # a replica waits for a disaster, unused on purpose
            or _sku(item, "tier") == "DataWarehouse"
            or created is None
            or datetime.now(UTC) - created < timedelta(days=DAYS)
        ):
            return None
        usage = await measured(
            self.caller(context),
            item["id"],
            {
                "cpu_percent": "maximum",
                "connection_successful": "total",
                "sessions_count": "maximum",
            },
        )
        # A session opened before the 30 days would make no new connection.
        if (
            not usage.watched("cpu_percent", "maximum")
            or usage.total("connection_successful")
            or usage.peak("sessions_count")
            or usage.peak("cpu_percent") > self.MAX_IDLE_CPU
        ):
            return None
        return Proof(
            guidance.idle_sql_database(item, context.account_identifier),
            {
                "sku": _sku(item),
                "connections_30_days": 0,
                "peak_cpu_percent": usage.peak("cpu_percent"),
            },
        )


class UnusedRedis(_UnusedCheck):
    spec = UNUSED_REDIS
    kind, resource_type = "redis_caches", "redis_cache"
    required_actions = ("Microsoft.Cache/redis/read", METRICS_READ, COSTS_READ)
    READS_AND_WRITES = ("cachehits", "cachemisses", "getcommands", "setcommands")
    # Azure keeps a few connections of its own on every cache.
    MAX_AZURE_CLIENTS = 10

    async def prove(self, context: CheckContext, item: dict[str, Any]) -> Proof | None:
        if properties(item).get("linkedServers"):
            return None  # one side of a geo-replication
        usage = await measured(
            self.caller(context),
            item["id"],
            {
                "connectedclients": "maximum",
                "totalkeys": "maximum",
                **dict.fromkeys(self.READS_AND_WRITES, "total"),
            },
        )
        # Lists, streams and messages are not "gets" or "sets": an empty cache with
        # nobody connected is the only sure sign.
        if (
            not usage.watched("connectedclients", "maximum")
            or any(usage.total(metric) for metric in self.READS_AND_WRITES)
            or usage.peak("totalkeys")
            or usage.peak("connectedclients") > self.MAX_AZURE_CLIENTS
        ):
            return None
        sku = properties(item).get("sku") or {}
        size = f"{sku.get('name', '')} {sku.get('family', '')}{sku.get('capacity', '')}".strip()
        return Proof(
            guidance.unused_redis(item, context.account_identifier),
            {"sku": size, "keys": 0, "peak_clients": usage.peak("connectedclients")},
        )
