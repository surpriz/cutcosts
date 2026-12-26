"""A resource CloudWatch says nothing about is unknown, never idle.

Found on a real account: running Fargate tasks, a database cluster and whole
EKS clusters were reported as waste.
"""

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from app.providers.aws import AWSProvider
from tests.checks.aws_fakes import FakeAws

REGION = "eu-west-3"
OLD = datetime.now(timezone.utc) - timedelta(days=200)
ALB = "arn:aws:elasticloadbalancing:eu-west-3:123456789012:loadbalancer/app/web/50dc6c495c0c9188"


def provider(aws: FakeAws) -> AWSProvider:
    return AWSProvider(session=aws, regions=[REGION])  # type: ignore[arg-type]


def metrics(aws: FakeAws, *values: float) -> FakeAws:
    points = [
        {"Timestamp": OLD, "Sum": v, "Average": v, "Maximum": v, "Minimum": v} for v in values
    ]
    return aws.on("cloudwatch", "get_metric_statistics", {"Datapoints": points})


def neptune(engine: str = "neptune") -> FakeAws:
    cluster = {"DBClusterIdentifier": "graph", "ClusterCreateTime": OLD, "Engine": engine}
    return FakeAws().on("neptune", "describe_db_clusters", {"DBClusters": [cluster]})


def documentdb(engine: str = "docdb") -> FakeAws:
    cluster = {
        "DBClusterIdentifier": "docs",
        "ClusterCreateTime": OLD,
        "Engine": engine,
        "DBClusterMembers": [{}],
    }
    return FakeAws().on("docdb", "describe_db_clusters", {"DBClusters": [cluster]})


def redshift() -> FakeAws:
    cluster = {"ClusterIdentifier": "dwh", "ClusterCreateTime": OLD, "NumberOfNodes": 1}
    return FakeAws().on("redshift", "describe_clusters", {"Clusters": [cluster]})


CLUSTERS = [
    ("scan_idle_neptune_clusters", neptune),
    ("scan_idle_documentdb_clusters", documentdb),
    ("scan_idle_redshift_clusters", redshift),
]


@pytest.mark.parametrize(("scan", "account"), CLUSTERS)
async def test_only_a_measured_zero_is_idle(scan: str, account: Any) -> None:
    unmeasured = await getattr(provider(metrics(account())), scan)(REGION)
    idle = await getattr(provider(metrics(account(), 0.0)), scan)(REGION)
    busy = await getattr(provider(metrics(account(), 12.0)), scan)(REGION)

    assert (len(unmeasured), len(idle), len(busy)) == (0, 1, 0)


@pytest.mark.parametrize(
    ("scan", "account"),
    [
        ("scan_idle_neptune_clusters", neptune),
        ("scan_idle_documentdb_clusters", documentdb),
    ],
)
async def test_an_aurora_cluster_is_not_taken_for_another_engine(scan: str, account: Any) -> None:
    aws = metrics(account(engine="aurora-postgresql"), 0.0)
    assert await getattr(provider(aws), scan)(REGION) == []


def fargate() -> FakeAws:
    task = {
        "taskArn": "arn:aws:ecs:eu-west-3:123456789012:task/prod/abc",
        "taskDefinitionArn": "td",
        "lastStatus": "RUNNING",
        "createdAt": OLD,
        "startedAt": OLD,
        "group": "service:api",
        "cpu": "1024",
        "memory": "2048",
        "platformVersion": "1.4.0",
        "capacityProviderName": "FARGATE_SPOT",
    }
    service = {"desiredCount": 1, "runningCount": 1}
    return (
        FakeAws()
        .on("ecs", "list_clusters", {"clusterArns": ["arn:aws:ecs:eu-west-3:1:cluster/prod"]})
        .on("ecs", "list_tasks", {"taskArns": [task["taskArn"]]})
        .on("ecs", "describe_tasks", {"tasks": [task]})
        .on("ecs", "describe_services", {"services": [service]})
        .on("logs", "describe_log_groups", {"logGroups": []})
    )


async def test_a_running_task_without_container_insights_is_not_idle() -> None:
    unmeasured = await provider(metrics(fargate())).scan_fargate_tasks(REGION)
    idle = await provider(metrics(fargate(), 0.0)).scan_fargate_tasks(REGION)

    assert unmeasured == []
    assert [o.resource_metadata["orphan_type"] for o in idle] == ["idle_task_no_traffic"]


async def test_an_alb_is_looked_up_under_the_name_cloudwatch_uses() -> None:
    lb = {
        "LoadBalancerArn": ALB,
        "LoadBalancerName": "web",
        "Type": "application",
        "Scheme": "internet-facing",
        "CreatedTime": OLD,
        "VpcId": "vpc-1",
        "State": {"Code": "active"},
        "AvailabilityZones": [],
        "SecurityGroups": [],
    }

    def requests(**params: Any) -> dict[str, Any]:
        known = params["Dimensions"][0]["Value"] == "app/web/50dc6c495c0c9188"
        return {"Datapoints": [{"Timestamp": OLD, "Sum": 90_000.0}] if known else []}

    health = {"TargetHealthDescriptions": [{"TargetHealth": {"State": "healthy"}}]}
    aws = (
        FakeAws()
        .on("elbv2", "describe_load_balancers", {"LoadBalancers": [lb]})
        .on("elbv2", "describe_listeners", {"Listeners": [{"ListenerArn": "l", "Port": 443}]})
        .on("elbv2", "describe_target_groups", {"TargetGroups": [{"TargetGroupArn": "tg"}]})
        .on("elbv2", "describe_target_health", health)
        .on("elbv2", "describe_tags", {"TagDescriptions": []})
        .on("elb", "describe_load_balancers", {"LoadBalancerDescriptions": []})
        .on("cloudwatch", "get_metric_statistics", requests)
    )

    assert await provider(aws).scan_unused_load_balancers(REGION) == []
    assert aws.count("get_metric_statistics") == 1


@pytest.mark.parametrize("helper", ["_get_ec2_network_metrics", "_get_eip_nat_gateway_metrics"])
async def test_traffic_helpers_tell_unknown_from_zero(helper: str) -> None:
    refused = FakeAws().on("cloudwatch", "get_metric_statistics", RuntimeError("AccessDenied"))

    assert await getattr(provider(metrics(FakeAws())), helper)("id", REGION) is None
    assert await getattr(provider(refused), helper)("id", REGION) is None
    assert (await getattr(provider(metrics(FakeAws(), 0.0)), helper)("id", REGION))[
        "total_traffic_gb"
    ] == 0


async def test_a_price_we_cannot_prove_is_not_a_saving() -> None:
    """Spot, sizing and office hours were fixed shares of an estimated price."""
    group = {
        "instanceTypes": ["t2.medium"],
        "scalingConfig": {"desiredSize": 5},
        "status": "ACTIVE",
    }
    eks = (
        FakeAws()
        .on("eks", "list_clusters", {"clusters": ["dev-1"]})
        .on(
            "eks",
            "describe_cluster",
            {"cluster": {"createdAt": OLD, "version": "1.36", "status": "ACTIVE"}},
        )
        .on("eks", "list_nodegroups", {"nodegroups": ["ng"]})
        .on("eks", "list_fargate_profiles", {"fargateProfileNames": []})
        .on("eks", "describe_nodegroup", {"nodegroup": group})
    )
    task = fargate()
    [running] = task.resolve("ecs", REGION, "describe_tasks")["tasks"]  # type: ignore[index]
    running["capacityProviderName"] = "FARGATE"
    database = {
        "DBInstanceIdentifier": "dev-db",
        "DBInstanceStatus": "available",
        "DBInstanceClass": "db.serverless",
        "Engine": "aurora-postgresql",
        "AllocatedStorage": 1,
        "BackupRetentionPeriod": 7,
        "InstanceCreateTime": OLD,
    }
    rds = metrics(FakeAws(), 3.0).on("rds", "describe_db_instances", {"DBInstances": [database]})

    assert await provider(eks).scan_idle_eks_clusters(REGION) == []
    assert await provider(metrics(task, 5000.0)).scan_fargate_tasks(REGION) == []
    assert await provider(rds).scan_stopped_databases(REGION) == []


async def test_missing_backups_are_a_risk_not_a_saving() -> None:
    database = {
        "DBInstanceIdentifier": "db",
        "DBInstanceStatus": "available",
        "DBInstanceClass": "db.t3.micro",
        "Engine": "postgres",
        "AllocatedStorage": 100,
        "BackupRetentionPeriod": 0,
        "InstanceCreateTime": OLD,
    }
    rds = metrics(FakeAws(), 3.0).on("rds", "describe_db_instances", {"DBInstances": [database]})
    [found] = await provider(rds).scan_stopped_databases(REGION)
    assert found.resource_metadata["orphan_type"] == "no_backups"
    assert found.estimated_monthly_cost == 0
