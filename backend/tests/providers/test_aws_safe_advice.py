"""Healthy network resources are never reported: deleting them cuts the traffic.

Found on a real account: four NAT gateways carrying tens of gigabytes were
"unused" because they sat in a public subnet, where they have to be.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.providers.aws import AWSProvider
from tests.checks.aws_fakes import FakeAws

REGION = "eu-west-3"
OLD = datetime.now(timezone.utc) - timedelta(days=421)
GB = 1024**3


def account(*nat_ids: str, traffic: float | None) -> AWSProvider:
    """A VPC as AWS documents it: NAT in the public subnet, used by a private one."""
    gateways = [
        {
            "NatGatewayId": nat_id,
            "VpcId": "vpc-1",
            "SubnetId": "subnet-public",
            "State": "available",
            "CreateTime": OLD,
        }
        for nat_id in nat_ids
    ]
    tables = [
        {
            "VpcId": "vpc-1",
            "Associations": [{"SubnetId": "subnet-public"}],
            "Routes": [{"GatewayId": "igw-1"}],
        },
        {
            "VpcId": "vpc-1",
            "Associations": [{"SubnetId": "subnet-private"}],
            "Routes": [{"NatGatewayId": nat_id} for nat_id in nat_ids],
        },
    ]
    igw = {"InternetGatewayId": "igw-1", "Attachments": [{"VpcId": "vpc-1", "State": "available"}]}
    subnet = {"SubnetId": "subnet-public", "VpcId": "vpc-1", "AvailabilityZone": "eu-west-3a"}
    points = [] if traffic is None else [{"Timestamp": OLD, "Sum": traffic}]
    aws = (
        FakeAws()
        .on("ec2", "describe_nat_gateways", {"NatGateways": gateways})
        .on("ec2", "describe_route_tables", {"RouteTables": tables})
        .on("ec2", "describe_internet_gateways", {"InternetGateways": [igw]})
        .on("ec2", "describe_subnets", {"Subnets": [subnet]})
        .on("cloudwatch", "get_metric_statistics", {"Datapoints": points})
    )
    return AWSProvider(session=aws, regions=[REGION])  # type: ignore[arg-type]


async def scan(provider: AWSProvider) -> list[dict[str, Any]]:
    return [
        {"id": orphan.resource_id, **orphan.resource_metadata}
        for orphan in await provider.scan_unused_nat_gateways(REGION)
    ]


@pytest.mark.parametrize("traffic", [100 * GB, None], ids=["busy", "not measured"])
async def test_a_nat_gateway_in_a_public_subnet_is_normal(traffic: float | None) -> None:
    assert await scan(account("nat-1", traffic=traffic)) == []


async def test_a_nat_gateway_without_traffic_is_still_found() -> None:
    [found] = await scan(account("nat-1", traffic=0.0))
    assert found["orphan_type"] == "zero_traffic"


async def test_one_of_two_redundant_gateways_always_stays() -> None:
    [found] = await scan(account("nat-1", "nat-2", traffic=100 * GB))
    assert (found["id"], found["orphan_type"]) == ("nat-2", "redundant_same_az")
    assert "nused" not in found["orphan_reason"]


async def test_load_balancers_are_not_told_to_sleep_at_night() -> None:
    # No answer is faked: any AWS call would fail the test.
    provider = AWSProvider(session=FakeAws(), regions=[REGION])  # type: ignore[arg-type]
    assert await provider.scan_load_balancer_idle_patterns(REGION) == []
    assert await provider.scan_load_balancer_cross_zone_disabled(REGION) == []


async def test_a_nat_gateway_with_less_traffic_is_not_obsolete() -> None:
    # No answer is faked: any AWS call would fail the test.
    provider = AWSProvider(session=FakeAws(), regions=[REGION])  # type: ignore[arg-type]
    assert await provider.scan_nat_gateway_obsolete_migration(REGION) == []
    assert await provider.scan_nat_gateway_dev_test_unused_hours(REGION) == []
