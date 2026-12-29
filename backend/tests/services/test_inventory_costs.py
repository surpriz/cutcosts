"""What the inventory says a resource costs, and when it calls one unused."""

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

from app.providers.aws import AWSProvider
from app.services.inventory_scanner import AWSInventoryScanner, _mean
from tests.checks.aws_fakes import FakeAws, price_list

REGION = "eu-west-3"
OLD = datetime(2026, 1, 1, tzinfo=timezone.utc)


def scanner(aws: FakeAws) -> AWSInventoryScanner:
    provider = SimpleNamespace(session=aws, PRICING=AWSProvider.PRICING)
    return AWSInventoryScanner(provider)


def nat(*sums: float) -> FakeAws:
    gateway = {"NatGatewayId": "nat-1", "State": "available", "CreateTime": OLD, "Tags": []}
    return (
        FakeAws()
        .on("ec2", "describe_nat_gateways", {"NatGateways": [gateway]})
        .on("cloudwatch", "get_metric_statistics", {"Datapoints": [{"Sum": s} for s in sums]})
    )


async def test_traffic_is_the_sum_of_every_point_cloudwatch_returns() -> None:
    """Thirty days come back as two points: the first one alone read as zero."""
    [gateway] = await scanner(nat(0.0, 200 * 1024**3)).scan_aws_nat_gateways(REGION)
    assert gateway.resource_metadata["data_processed_gb"] == 200
    assert (gateway.is_optimizable, gateway.is_orphan) == (False, False)


async def test_an_unmeasured_gateway_is_not_called_unused() -> None:
    [unknown] = await scanner(nat()).scan_aws_nat_gateways(REGION)
    [idle] = await scanner(nat(0.0)).scan_aws_nat_gateways(REGION)

    assert (unknown.is_optimizable, unknown.utilization_status) == (False, "unknown")
    assert idle.potential_monthly_savings == idle.estimated_monthly_cost > 0


@pytest.mark.parametrize(
    ("instance", "expected"),
    [
        ({"State": {"Name": "running"}}, 0.085 * 730),
        ({"State": {"Name": "stopped"}}, 0.0),  # its volumes are listed on their own
        ({"State": {"Name": "running"}, "InstanceLifecycle": "spot"}, 0.01 * 730),
    ],
)
async def test_an_instance_costs_its_price_in_its_region(
    instance: dict[str, Any], expected: float
) -> None:
    aws = (
        FakeAws()
        .on(
            "pricing",
            "get_products",
            price_list(
                ("0.085", {"usagetype": "EUW3-BoxUsage:t3a.large"}),
                ("0.2", {"usagetype": "EUW3-UnusedBox:t3a.large"}),
            ),
        )
        .on("ec2", "describe_spot_price_history", {"SpotPriceHistory": [{"SpotPrice": "0.01"}]})
    )
    async with aws.client("ec2", REGION) as ec2:
        cost = await scanner(aws)._ec2_monthly_cost(
            ec2, {"InstanceType": "t3a.large", **instance}, REGION
        )
    assert cost == pytest.approx(expected)


async def test_serverless_database_costs_the_capacity_it_used() -> None:
    aws = (
        FakeAws()
        .on(
            "pricing",
            "get_products",
            price_list(("0.14", {"usagetype": "EUW3-Aurora:ServerlessV2Usage"})),
        )
        .on(
            "cloudwatch",
            "get_metric_statistics",
            {"Datapoints": [{"Average": 0.5}, {"Average": 1.5}]},
        )
    )
    database = {"DBInstanceClass": "db.serverless", "DBInstanceIdentifier": "db"}
    async with aws.client("cloudwatch", REGION) as cloudwatch:
        cost = await scanner(aws)._rds_instance_cost(cloudwatch, database, REGION)
    assert cost == pytest.approx(0.14 * 730)


async def test_the_nodes_of_a_cluster_are_not_counted_twice() -> None:
    group = {"scalingConfig": {"desiredSize": 6}, "instanceTypes": ["t3a.large"]}
    cluster = {"name": "live", "arn": "arn", "createdAt": OLD, "status": "ACTIVE"}
    aws = (
        FakeAws()
        .on("eks", "list_clusters", {"clusters": ["live"]})
        .on("eks", "describe_cluster", {"cluster": cluster})
        .on("eks", "list_nodegroups", {"nodegroups": ["ng"]})
        .on("eks", "describe_nodegroup", {"nodegroup": group})
        .on("eks", "list_fargate_profiles", {"fargateProfileNames": []})
        .on("cloudwatch", "get_metric_statistics", {"Datapoints": [{"Average": 3.0}]})
    )
    [found] = await scanner(aws).scan_eks_clusters(REGION)
    assert found.estimated_monthly_cost == 73
    # A low CPU is not a saving.
    assert (found.is_optimizable, found.potential_monthly_savings) == (False, 0.0)


def test_a_guess_is_never_an_amount() -> None:
    low_cpu = {"InstanceType": "t3.large"}
    result = scanner(FakeAws())._calculate_ec2_optimization(low_cpu, 3.0, 100.0, "running")
    assert result[0] is True and result[3] == 0.0


async def test_a_public_address_in_use_costs_money_but_is_not_a_saving() -> None:
    """Load balancers and NAT gateways hold theirs without any instance."""
    used = {"AllocationId": "eip-1", "AssociationId": "a", "NetworkInterfaceId": "eni-1"}
    aws = FakeAws().on("ec2", "describe_addresses", {"Addresses": [used]})
    [address] = await scanner(aws).scan_elastic_ips(REGION)
    assert address.estimated_monthly_cost == pytest.approx(3.65)
    assert (address.is_optimizable, address.potential_monthly_savings) == (False, 0.0)


@pytest.mark.parametrize("calls_in_the_short_point", [1, 100, 5_000])
def test_an_average_does_not_move_with_the_hour_of_the_scan(calls_in_the_short_point: int) -> None:
    """Thirty days come back as two unequal points: each weighs its samples."""
    total_calls, total_time = 10_000, 10_000 * 200.0
    short_time = calls_in_the_short_point * 900.0 if calls_in_the_short_point < 2_000 else 1_000_000
    rest = total_calls - calls_in_the_short_point
    points = [
        {
            "Average": short_time / calls_in_the_short_point,
            "SampleCount": calls_in_the_short_point,
        },
        {"Average": (total_time - short_time) / rest, "SampleCount": rest},
    ]
    assert _mean(points) == pytest.approx(200.0)
    assert _mean([]) == 0.0
