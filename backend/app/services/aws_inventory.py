"""Inventory of every AWS region of an account (the "Cost Optimization" screen).

The scanner lists one service in one region per call. This module decides what
to call and how much at once: one service at a time in a region, several
regions together. A service that cannot be read is logged and left out; it
never hides the others.
"""

import asyncio
from typing import Any, Protocol

import structlog

from app.core.concurrency import GLOBAL_LANE, RegionLanes

logger = structlog.get_logger(__name__)

REGIONAL_SCANS = (
    "scan_ec2_instances",
    "scan_ebs_volumes",
    "scan_elastic_ips",
    "scan_aws_load_balancers",
    "scan_ebs_snapshots",
    "scan_aws_nat_gateways",
    "scan_rds_instances",
    "scan_eks_clusters",
    "scan_lambda_functions",
    "scan_dynamodb_tables",
    "scan_fargate_tasks",
    "scan_elasticache_clusters",
    "scan_kinesis_streams",
    "scan_efs_file_systems",
    "scan_opensearch_domains",
    "scan_api_gateways",
    "scan_cloudwatch_log_groups",
    "scan_ecs_clusters",
    "scan_vpc_endpoints",
    "scan_neptune_clusters",
    "scan_msk_clusters",
    "scan_redshift_clusters",
    "scan_vpn_connections",
    "scan_transit_gateway_attachments",
    "scan_documentdb_clusters",
)
# Once per account, with the arguments they take.
GLOBAL_SCANS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("scan_s3_buckets", ()),
    ("scan_cloudfront_distributions", ()),
    ("scan_global_accelerators", ("us-west-2",)),  # its API only answers there
)


class InventoryResource(Protocol):
    resource_type: str
    resource_id: str
    region: str


async def collect_aws_inventory(
    scanner: Any, regions: list[str], concurrency: int
) -> list[InventoryResource]:
    """Everything the scanner finds, in every region of ``regions``."""
    lanes = RegionLanes(concurrency)

    async def one(name: str, *args: str) -> list[InventoryResource]:
        try:
            found: list[InventoryResource] = await getattr(scanner, name)(*args)
            return found
        except Exception as exc:  # noqa: BLE001 - one service must not hide the others
            logger.warning(
                "inventory.scan_skipped", scan=name, region=args, error=type(exc).__name__
            )
            return []

    async def region_inventory(region: str) -> list[InventoryResource]:
        async def visit() -> list[InventoryResource]:
            return [item for name in REGIONAL_SCANS for item in await one(name, region)]

        return await lanes.run(region, visit)

    async def global_inventory() -> list[InventoryResource]:
        async def visit() -> list[InventoryResource]:
            return [item for name, args in GLOBAL_SCANS for item in await one(name, *args)]

        return await lanes.run(GLOBAL_LANE, visit)

    parts = await asyncio.gather(global_inventory(), *(region_inventory(r) for r in regions))
    return [item for part in parts for item in part]
