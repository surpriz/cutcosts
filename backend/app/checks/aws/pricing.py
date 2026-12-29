"""Monthly cost of a resource, from the AWS Price List API (master plan 10.1).

The cost and usage report is not wired yet, so the cost of a resource is its
on-demand list price (``pricing:GetProducts``) times its size. That is an
estimate, and every finding says so in ``evidence["cost"]``.

Never a guess: when a price cannot be found, or several prices match and we
cannot tell which one applies, the cost is reported as unavailable (amount 0,
``status = "unavailable"`` and the reason). A missing price never makes a
control fail: the security problem is real whatever it costs.
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from app.checks.aws.client import AWS_CONFIG
from app.domain.money import Money

PRICE_CURRENCY = "USD"
HOURS_PER_MONTH = Decimal("730")
PRICING_API_REGION = "us-east-1"  # the Price List API only answers there
MAX_PRICE_PAGES = 5


@dataclass(frozen=True)
class CostEstimate:
    """A monthly cost and how it was obtained, for ``Finding.evidence``."""

    money: Money
    basis: dict[str, Any]

    @classmethod
    def free(cls, reason: str) -> "CostEstimate":
        """The resource itself is not billed (security group, DNS record)."""
        return cls(Money.zero(PRICE_CURRENCY), {"status": "not_billed", "reason": reason})

    @classmethod
    def unavailable(cls, reason: str) -> "CostEstimate":
        return cls(Money.zero(PRICE_CURRENCY), {"status": "unavailable", "reason": reason})


@dataclass
class Component:
    label: str
    quantity: Decimal | None
    unit: str
    unit_price: Decimal | None
    missing_reason: str | None = None


def combine(components: list[Component], note: str | None = None) -> CostEstimate:
    """Sum the components, or report the cost unavailable if one is unknown."""
    missing = [c for c in components if c.unit_price is None or c.quantity is None]
    if missing:
        reasons = "; ".join(f"{c.label}: {c.missing_reason or 'unknown'}" for c in missing)
        return CostEstimate.unavailable(reasons)
    total = sum(
        (c.quantity * c.unit_price for c in components if c.quantity and c.unit_price),
        Decimal("0"),
    )
    basis: dict[str, Any] = {
        "status": "estimated",
        "method": "aws_price_list_on_demand",
        "components": [
            {
                "label": c.label,
                "quantity": str(c.quantity),
                "unit": c.unit,
                "unit_price_usd": str(c.unit_price),
            }
            for c in components
        ],
    }
    if note:
        basis["note"] = note
    return CostEstimate(Money(total, PRICE_CURRENCY).rounded(), basis)


# Engine names of the RDS API -> ``databaseEngine`` of the Price List.
RDS_ENGINES = {
    "postgres": "PostgreSQL",
    "mysql": "MySQL",
    "mariadb": "MariaDB",
    "aurora-postgresql": "Aurora PostgreSQL",
    "aurora-mysql": "Aurora MySQL",
    "aurora": "Aurora MySQL",
}
# Storage types of the RDS API -> ``volumeType`` of the Price List.
RDS_VOLUME_TYPES = {
    "gp2": "General Purpose",
    "gp3": "General Purpose-GP3",
    "io1": "Provisioned IOPS",
    "io2": "Provisioned IOPS-IO2",
    "standard": "Magnetic",
}


@dataclass
class PriceBook:
    """On-demand USD prices, fetched once per scan through the customer session."""

    session: Any
    _cache: dict[tuple[Any, ...], tuple[Decimal | None, str | None]] = field(default_factory=dict)

    async def _price(
        self,
        service: str,
        filters: dict[str, str],
        pick: Callable[[dict[str, Any]], bool] | None = None,
        pick_key: str = "",
        tier_begin: str | None = None,
    ) -> tuple[Decimal | None, str | None]:
        """One unit price, or (None, reason) when absent or ambiguous.

        ``pick_key`` names the ``pick`` filter in the cache key.
        """
        key = (service, tuple(sorted(filters.items())), pick_key, tier_begin)
        if key in self._cache:
            return self._cache[key]

        prices: set[Decimal] = set()
        try:
            async with self.session.client(
                "pricing", region_name=PRICING_API_REGION, config=AWS_CONFIG
            ) as client:
                request: dict[str, Any] = {
                    "ServiceCode": service,
                    "Filters": [
                        {"Type": "TERM_MATCH", "Field": name, "Value": value}
                        for name, value in filters.items()
                    ],
                    "FormatVersion": "aws_v1",
                    "MaxResults": 100,
                }
                for _ in range(MAX_PRICE_PAGES):
                    page = await client.get_products(**request)
                    for raw in page.get("PriceList", []):
                        product = json.loads(raw) if isinstance(raw, str) else raw
                        if pick is None or pick(product.get("product", {}).get("attributes", {})):
                            prices.update(_on_demand_usd(product, tier_begin))
                    if not page.get("NextToken"):
                        break
                    request["NextToken"] = page["NextToken"]
        except (ClientError, BotoCoreError) as exc:
            code = (
                exc.response.get("Error", {}).get("Code", "Unknown")
                if isinstance(exc, ClientError)
                else type(exc).__name__
            )
            outcome: tuple[Decimal | None, str | None] = (None, f"price list error {code}")
            self._cache[key] = outcome
            return outcome

        if not prices:
            outcome = (None, "no matching price")
        elif len(prices) > 1:
            outcome = (None, "several prices match, cannot tell which applies")
        else:
            outcome = (prices.pop(), None)
        self._cache[key] = outcome
        return outcome

    async def s3_standard_gb_month(self, region: str) -> tuple[Decimal | None, str | None]:
        return await self._price(
            "AmazonS3",
            {"regionCode": region, "productFamily": "Storage", "volumeType": "Standard"},
            tier_begin="0",
        )

    async def ebs_snapshot_gb_month(self, region: str) -> tuple[Decimal | None, str | None]:
        return await self._price(
            "AmazonEC2",
            {"regionCode": region, "productFamily": "Storage Snapshot"},
            pick=_EBS_SNAPSHOT_USAGE,
            pick_key="ebs-snapshot-usage",
        )

    async def rds_backup_gb_month(self, region: str) -> tuple[Decimal | None, str | None]:
        return await self._price(
            "AmazonRDS",
            {"regionCode": region, "productFamily": "Storage Snapshot"},
            pick=_RDS_BACKUP_USAGE,
            pick_key="rds-charged-backup",
        )

    async def rds_instance_hour(
        self,
        region: str,
        instance_class: str,
        engine: str,
        multi_az: bool,
        storage_type: str = "",
    ) -> tuple[Decimal | None, str | None]:
        price_engine = RDS_ENGINES.get(engine)
        if price_engine is None:
            # SQL Server and Oracle prices depend on edition and licence model.
            return None, f"engine {engine} not priced automatically"
        aurora = engine.startswith("aurora")
        if aurora and storage_type == "aurora-iopt1":
            # Aurora I/O-Optimized instances cost about 30 % more.
            pick, pick_key = _AURORA_IO_OPTIMIZED_USAGE, "rds-instance-io-optimized"
        else:
            # Excludes reservation placeholders (UnusedBox), SQL Server
            # mirroring and I/O-Optimized prices.
            pick, pick_key = _INSTANCE_USAGE, "rds-instance-usage"
        return await self._price(
            "AmazonRDS",
            {
                "regionCode": region,
                "productFamily": "Database Instance",
                "instanceType": instance_class,
                "databaseEngine": price_engine,
                # Aurora replicas are separate instances, always priced Single-AZ.
                "deploymentOption": "Multi-AZ" if multi_az and not aurora else "Single-AZ",
            },
            pick=pick,
            pick_key=pick_key,
        )

    async def rds_storage_gb_month(
        self, region: str, storage_type: str, multi_az: bool
    ) -> tuple[Decimal | None, str | None]:
        volume_type = RDS_VOLUME_TYPES.get(storage_type)
        if volume_type is None:
            return None, f"storage type {storage_type} not priced automatically"
        return await self._price(
            "AmazonRDS",
            {
                "regionCode": region,
                "productFamily": "Database Storage",
                "volumeType": volume_type,
                "deploymentOption": "Multi-AZ" if multi_az else "Single-AZ",
            },
            pick=_not_aurora,
            pick_key="not-aurora",
        )

    async def ebs_volume_gb_month(
        self, region: str, volume_type: str
    ) -> tuple[Decimal | None, str | None]:
        """Storage price of an EBS volume (provisioned IOPS/throughput not included)."""
        return await self._price(
            "AmazonEC2",
            {"regionCode": region, "productFamily": "Storage", "volumeApiName": volume_type},
            pick=_EBS_VOLUME_USAGE,
            pick_key="ebs-volume-usage",
        )

    async def ec2_instance_hour(
        self, region: str, instance_type: str, windows: bool = False
    ) -> tuple[Decimal | None, str | None]:
        return await self._price(
            "AmazonEC2",
            {
                "regionCode": region,
                "instanceType": instance_type,
                "operatingSystem": "Windows" if windows else "Linux",
                "licenseModel": "No License required",
                "preInstalledSw": "NA",
                "tenancy": "Shared",
                "capacitystatus": "Used",
            },
            pick=_BOX_USAGE,
            pick_key="ec2-box-usage",
        )

    async def fargate_hour(
        self, region: str, unit: str, arm: bool
    ) -> tuple[Decimal | None, str | None]:
        """Price of one vCPU (``unit="vCPU"``) or one GB (``unit="GB"``) for an hour."""
        kind = f"Fargate-ARM-{unit}-Hours" if arm else f"Fargate-{unit}-Hours"
        return await self._price(
            "AmazonECS",
            # Narrows several hundred products down to the few that are Fargate.
            {
                "regionCode": region,
                **({"cputype": "perCPU"} if unit == "vCPU" else {"memorytype": "perGB"}),
            },
            pick=_usagetype_matches(rf"^([A-Z]{{2,4}}\d?-)?{kind}(:perCPU)?$"),
            pick_key=kind,
        )

    async def aurora_capacity_hour(self, region: str) -> tuple[Decimal | None, str | None]:
        """One Aurora Serverless v2 capacity unit for an hour, standard storage."""
        return await self._price(
            "AmazonRDS",
            {"regionCode": region, "productFamily": "ServerlessV2"},
            pick=_AURORA_CAPACITY_USAGE,
            pick_key="aurora-serverless-v2",
        )


async def rds_monthly_cost(book: PriceBook, region: str, instance: dict[str, Any]) -> CostEstimate:
    """On-demand monthly cost of an RDS instance: compute plus storage."""
    engine = str(instance.get("Engine", ""))
    instance_class = str(instance.get("DBInstanceClass", ""))
    multi_az = bool(instance.get("MultiAZ"))
    stopped = instance.get("DBInstanceStatus") == "stopped"
    components: list[Component] = []
    note = "On-demand list price, 730 hours a month"
    if stopped:
        note += "; instance stopped, compute not billed while it stays stopped"
    else:
        hourly, hourly_reason = await book.rds_instance_hour(
            region,
            instance_class,
            engine,
            multi_az,
            storage_type=str(instance.get("StorageType", "")),
        )
        components.append(
            Component(
                f"{instance_class} {engine} {'Multi-AZ' if multi_az else 'Single-AZ'}",
                HOURS_PER_MONTH,
                "hour",
                hourly,
                missing_reason=hourly_reason,
            )
        )
    if engine.startswith("aurora"):
        note += "; Aurora storage is billed on the cluster and not included"
    else:
        storage_gb = instance.get("AllocatedStorage")
        storage_type = str(instance.get("StorageType", ""))
        price, price_reason = await book.rds_storage_gb_month(region, storage_type, multi_az)
        components.append(
            Component(
                f"{storage_type} storage",
                Decimal(storage_gb) if storage_gb is not None else None,
                "GB-month",
                price,
                missing_reason=price_reason if storage_gb is not None else "size unknown",
            )
        )
        note += "; provisioned IOPS and backups not included"
    if not components:
        return CostEstimate.unavailable("stopped Aurora instance: storage billed on the cluster")
    return combine(components, note=note)


def _usagetype_matches(pattern: str) -> Callable[[dict[str, Any]], bool]:
    regex = re.compile(pattern)

    def pick(attrs: dict[str, Any]) -> bool:
        return bool(regex.search(str(attrs.get("usagetype", ""))))

    return pick


# Excludes the ``VolumeUsage.MULTI_AZ_1.gp3`` prices listed next to the usual ones.
_EBS_VOLUME_USAGE = _usagetype_matches(r"(^|-)EBS:VolumeUsage(\.[a-z0-9]+)?$")
_EBS_SNAPSHOT_USAGE = _usagetype_matches(r"(^|-)EBS:SnapshotUsage$")
_RDS_BACKUP_USAGE = _usagetype_matches(r"(^|-)RDS:ChargedBackupUsage$")
_BOX_USAGE = _usagetype_matches(r"(^|-)BoxUsage:")
_AURORA_CAPACITY_USAGE = _usagetype_matches(r"(^|-)Aurora:ServerlessV2Usage$")
_INSTANCE_USAGE = _usagetype_matches(r"(^|-)(InstanceUsage|Multi-AZUsage):")
_AURORA_IO_OPTIMIZED_USAGE = _usagetype_matches(r"(^|-)InstanceUsageIOOptimized:")


def _not_aurora(attrs: dict[str, Any]) -> bool:
    return "aurora" not in str(attrs.get("databaseEngine", "")).lower()


def _on_demand_usd(product: dict[str, Any], tier_begin: str | None) -> set[Decimal]:
    prices: set[Decimal] = set()
    for term in product.get("terms", {}).get("OnDemand", {}).values():
        for dimension in term.get("priceDimensions", {}).values():
            if tier_begin is not None and dimension.get("beginRange") != tier_begin:
                continue
            usd = dimension.get("pricePerUnit", {}).get("USD")
            if usd is None:
                continue
            value = Decimal(usd)
            if value > 0:
                prices.add(value)
    return prices
