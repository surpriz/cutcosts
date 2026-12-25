"""CutCosts never advises deleting a bucket it has not seen empty."""

from typing import Any

import pytest

from app.services.inventory_scanner import AWSInventoryScanner


class FakeS3:
    def __init__(self, objects: int = 0, versions: int = 0, denied: bool = False) -> None:
        self.objects, self.versions, self.denied = objects, versions, denied

    async def __aenter__(self) -> "FakeS3":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None

    async def list_buckets(self) -> dict[str, Any]:
        return {"Buckets": [{"Name": "templates"}]}

    async def get_bucket_location(self, Bucket: str) -> dict[str, Any]:
        return {"LocationConstraint": "eu-north-1"}

    async def get_bucket_tagging(self, Bucket: str) -> dict[str, Any]:
        return {"TagSet": []}

    async def list_objects_v2(self, Bucket: str, MaxKeys: int) -> dict[str, Any]:
        if self.denied:
            raise PermissionError("AccessDenied")
        return {"KeyCount": min(self.objects, MaxKeys)}

    async def list_object_versions(self, Bucket: str, MaxKeys: int) -> dict[str, Any]:
        return {"Versions": [{}] * min(self.versions, MaxKeys)}

    async def get_metric_statistics(self, **_: Any) -> dict[str, Any]:
        return {"Datapoints": []}  # new or tiny bucket: AWS reports no size


class FakeSession:
    def __init__(self, s3: FakeS3) -> None:
        self.s3 = s3

    def client(self, *_: Any, **__: Any) -> FakeS3:
        return self.s3


@pytest.mark.parametrize(
    ("s3", "deletable"),
    [
        (FakeS3(), True),
        (FakeS3(objects=1), False),
        (FakeS3(versions=1), False),
        (FakeS3(denied=True), False),
    ],
    ids=["empty", "one small file", "old versions only", "listing refused"],
)
async def test_only_a_bucket_seen_empty_is_deletable(s3: FakeS3, deletable: bool) -> None:
    scanner = AWSInventoryScanner.__new__(AWSInventoryScanner)
    scanner.session = FakeSession(s3)

    [bucket] = await scanner.scan_s3_buckets()

    assert (bucket.is_optimizable, bucket.is_orphan) == (deletable, deletable)
    # No made-up amount: an empty bucket costs nothing.
    assert (bucket.estimated_monthly_cost, bucket.potential_monthly_savings) == (0, 0)
