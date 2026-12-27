"""The inventory covers every region, whatever its place in the list."""

import asyncio
from types import SimpleNamespace
from typing import Any

from app.services import aws_inventory
from app.services.aws_inventory import GLOBAL_SCANS, REGIONAL_SCANS, collect_aws_inventory
from app.services.inventory_scanner import AWSInventoryScanner


class FakeScanner:
    def __init__(self, failing: str | None = None) -> None:
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.failing = failing
        self.busy: set[str] = set()
        self.most_regions = 0

    def __getattr__(self, name: str) -> Any:
        async def scan(*args: str) -> list[Any]:
            region = args[0] if args else "global"
            assert region not in self.busy, "two calls at once in one region"
            self.busy.add(region)
            self.most_regions = max(self.most_regions, len(self.busy))
            await asyncio.sleep(0)
            self.busy.discard(region)
            self.calls.append((name, args))
            if name == self.failing:
                raise RuntimeError("denied")
            return [SimpleNamespace(resource_type=name, resource_id=region, region=region)]

        return scan


REGIONS = ["ap-south-1", "eu-north-1", "eu-west-3", "eu-central-1", "us-east-1"]


async def test_every_region_is_listed_and_global_services_once() -> None:
    scanner = FakeScanner()
    found = await collect_aws_inventory(scanner, REGIONS, concurrency=3)

    assert len(found) == len(REGIONS) * len(REGIONAL_SCANS) + len(GLOBAL_SCANS)
    assert {args for name, args in scanner.calls if name == "scan_ec2_instances"} == {
        (region,) for region in REGIONS
    }
    assert [name for name, _ in scanner.calls].count("scan_s3_buckets") == 1
    assert 1 < scanner.most_regions <= 3


async def test_a_service_that_fails_does_not_hide_the_others() -> None:
    found = await collect_aws_inventory(FakeScanner("scan_rds_instances"), ["eu-west-3"], 2)
    kinds = {item.resource_type for item in found}
    assert "scan_rds_instances" not in kinds
    assert {"scan_ec2_instances", "scan_documentdb_clusters"} <= kinds


def test_every_scan_of_the_scanner_is_called() -> None:
    existing = {name for name in dir(AWSInventoryScanner) if name.startswith("scan_")}
    called = set(REGIONAL_SCANS) | {name for name, _ in GLOBAL_SCANS}
    assert called == existing, aws_inventory.__name__
