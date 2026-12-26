"""AWS-21 and AWS-22: only what two weeks of usage and the bill can prove."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import botocore.session
import pytest
from botocore import xform_name
from botocore.validate import ParamValidator

from app.checks.aws.eks_spot import NonProductionNodesOnDemandCheck
from app.checks.aws.fargate import OversizedFargateServiceCheck, Size, smaller_size
from app.checks.engine.base import CheckContext, CheckFailedError
from app.domain.enums import DowntimeRisk, Environment
from tests.checks.aws_fakes import FakeAws, client_error, context

REGION = "eu-west-3"
OLD = datetime.now(timezone.utc) - timedelta(days=60)
HOURS = 336
CLUSTER = "arn:aws:ecs:eu-west-3:123456789012:cluster/runners"
SERVICE = "arn:aws:ecs:eu-west-3:123456789012:service/runners/worker"
Bill = dict[str, tuple[float, float]]


def bill(paid: Bill, on_demand: Bill) -> Any:
    """Cost Explorer: what was paid, then the part billed on demand."""

    def answer(**params: Any) -> dict[str, Any]:
        records = params["Filter"]["And"][0]["Dimensions"]["Values"]
        usage = paid if "SavingsPlanCoveredUsage" in records else on_demand
        groups = [
            {
                "Keys": [REGION, kind],
                "Metrics": {
                    "AmortizedCost": {"Amount": str(cost), "Unit": "USD"},
                    "UsageQuantity": {"Amount": str(quantity), "Unit": "N/A"},
                },
            }
            for kind, (cost, quantity) in usage.items()
        ]
        return {"ResultsByTime": [{"Groups": groups}]}

    return answer


# 0.04 USD per vCPU-hour and 0.004 USD per GB-hour really paid.
PAID: Bill = {
    "EUW3-Fargate-vCPU-Hours:perCPU": (40, 1000),
    "EUW3-Fargate-GB-Hours": (4, 1000),
    "EUW3-BoxUsage:t3.medium": (33.6, 672),  # two nodes at 0.05
}
PLENTY: Bill = {"EUW3-Fargate-vCPU-Hours:perCPU": (1000, 20000)}


def points(peak: float, hours: int = HOURS) -> dict[str, Any]:
    one = {"Average": 1.0, "SampleCount": 60.0}
    return {"Datapoints": [{**one, "Maximum": peak}] + [{**one, "Maximum": 0.5}] * (hours - 1)}


def fargate(
    *,
    cpu_peak: float = 30.0,
    memory_peak: float = 20.0,
    hours: int = HOURS,
    on_demand: Bill = PLENTY,
    service: dict[str, Any] | None = None,
    previous_memory: str | None = None,
    scaled: bool = False,
) -> FakeAws:
    described = {
        "serviceArn": SERVICE,
        "serviceName": "worker",
        "taskDefinition": "arn:aws:ecs:eu-west-3:123456789012:task-definition/worker:2",
        "runningCount": 1,
        "launchType": "FARGATE",
        "tags": [{"key": "env", "value": "prod"}],
        **(service or {}),
    }

    def definition(**params: Any) -> dict[str, Any]:
        latest = params["taskDefinition"].endswith(":2")
        changed = previous_memory is not None
        return {
            "taskDefinition": {
                "cpu": "1024",
                "memory": "4096" if latest or not previous_memory else previous_memory,
                "registeredAt": datetime.now(timezone.utc) if latest and changed else OLD,
            }
        }

    def metric(**params: Any) -> dict[str, Any]:
        peak = cpu_peak if params["MetricName"] == "CPUUtilization" else memory_peak
        return points(peak, hours)

    target = {"ResourceId": "service/runners/worker", "MinCapacity": 1, "MaxCapacity": 4}
    return (
        FakeAws()
        .on("ecs", "list_clusters", {"clusterArns": [CLUSTER]})
        .on("ecs", "list_services", {"serviceArns": [SERVICE]})
        .on("ecs", "describe_services", {"services": [described]})
        .on("ecs", "describe_task_definition", definition)
        .on(
            "application-autoscaling",
            "describe_scalable_targets",
            {"ScalableTargets": [target] if scaled else []},
        )
        .on("cloudwatch", "get_metric_statistics", metric)
        .on("ce", "get_cost_and_usage", bill(PAID, on_demand))
    )


async def test_an_oversized_service_saves_what_the_bill_says() -> None:
    aws = fargate()
    [draft] = await OversizedFargateServiceCheck().run(context(aws))

    # 1 vCPU / 4 GB -> 0.5 vCPU / 2 GB: (0.5 x 0.04 + 2 x 0.004) x 730 hours.
    assert draft.monthly_saving.amount == Decimal("20.44")
    assert draft.monthly_cost.amount == Decimal("40.88")
    assert draft.evidence["proposed_size"] == "0.5 vCPU / 2 GB"
    assert draft.resource.resource_id == SERVICE
    fix = draft.fix_guidance
    assert '.cpu = "512" | .memory = "2048"' in fix.cli
    assert "--cluster runners --service worker" in fix.cli and "eu-west-3" in fix.cli
    # No load balancer: replacing the task cuts what it was doing.
    assert fix.downtime_risk is DowntimeRisk.MEDIUM
    assert "no job is running" in fix.prerequisites[0]


async def test_behind_a_load_balancer_the_switch_is_smoother() -> None:
    aws = fargate(service={"loadBalancers": [{"targetGroupArn": "tg"}]})
    [draft] = await OversizedFargateServiceCheck().run(context(aws))
    assert draft.fix_guidance.downtime_risk is DowntimeRisk.LOW


@pytest.mark.parametrize(
    "case",
    [
        {"cpu_peak": 95.0, "memory_peak": 80.0},  # the average is low, the peak is not
        {"hours": 100},  # not two weeks of usage
        {"previous_memory": "8192"},  # a percentage of two different sizes
        {"scaled": True},
        {"service": {"runningCount": 0}},
        {"service": {"deploymentController": {"type": "CODE_DEPLOY"}}},
        {
            "service": {
                "launchType": None,
                "capacityProviderStrategy": [
                    {"capacityProvider": "FARGATE"},
                    {"capacityProvider": "FARGATE_SPOT"},
                ],
            }
        },
    ],
)
async def test_nothing_is_advised_without_proof(case: dict[str, Any]) -> None:
    aws = fargate(**case)
    assert await OversizedFargateServiceCheck().run(context(aws)) == []
    assert aws.count("get_cost_and_usage") == 0  # billed to the customer


async def test_usage_owed_to_a_savings_plan_saves_nothing() -> None:
    assert await OversizedFargateServiceCheck().run(context(fargate(on_demand={}))) == []


async def test_the_saving_stops_at_what_is_still_billed_on_demand() -> None:
    # 9.2 USD in 14 days is 20 USD a month; this control may use half of it.
    left: Bill = {"EUW3-Lambda-GB-Second": (9.2055, 1)}
    [draft] = await OversizedFargateServiceCheck().run(context(fargate(on_demand=left)))
    assert draft.monthly_saving.amount == pytest.approx(Decimal("10"), abs=Decimal("0.01"))


@pytest.mark.parametrize(
    ("current", "cpu", "memory", "expected"),
    [
        (Size(8192, 24576), 97.3, 14.2, Size(8192, 16384)),  # CPU kept, memory reduced
        (Size(1024, 3072), 100, 100, None),
        (Size(256, 512), 1, 1, None),  # already the smallest
        (Size(1024, 2048), 41, 10, None),  # 0.5 vCPU would be used at 82%
        (Size(1024, 2048), 39, 31, Size(512, 2048)),
    ],
)
def test_the_new_size_keeps_a_margin(
    current: Size, cpu: float, memory: float, expected: Size | None
) -> None:
    assert smaller_size(current, Decimal(str(cpu)), Decimal(str(memory))) == expected


def eks(
    cluster: str = "acme-dev",
    *,
    capacity: str = "ON_DEMAND",
    nodes: int = 2,
    spot: str = "0.01",
    on_demand: Bill = PLENTY,
    tags: dict[str, str] | None = None,
) -> FakeAws:
    group = {
        "nodegroupName": "workers",
        "nodegroupArn": f"arn:aws:eks:eu-west-3:123456789012:nodegroup/{cluster}/workers/1",
        "capacityType": capacity,
        "status": "ACTIVE",
        "createdAt": OLD,
        "amiType": "AL2023_x86_64_STANDARD",
        "scalingConfig": {"minSize": 1, "maxSize": 3, "desiredSize": nodes},
        "subnets": ["subnet-1", "subnet-2"],
        "nodeRole": "arn:aws:iam::123456789012:role/nodes",
        "labels": {"team": "a b"},
        "tags": tags or {},
    }
    instances = [{"InstanceId": f"i-{n}", "InstanceType": "t3.medium"} for n in range(nodes)]
    prices = [{"SpotPrice": "0.001"}, {"SpotPrice": spot}]
    return (
        FakeAws()
        .on("eks", "list_clusters", {"clusters": [cluster]})
        .on("eks", "describe_cluster", {"cluster": {"name": cluster, "tags": {}}})
        .on("eks", "list_nodegroups", {"nodegroups": ["workers"]})
        .on("eks", "describe_nodegroup", {"nodegroup": group})
        .on("ec2", "describe_instances", {"Reservations": [{"Instances": instances}]})
        .on("ec2", "describe_spot_price_history", {"SpotPriceHistory": prices})
        .on("cloudwatch", "get_metric_statistics", points(50))
        .on("ce", "get_cost_and_usage", bill(PAID, on_demand))
    )


async def test_dev_nodes_save_the_gap_with_the_highest_spot_price() -> None:
    [draft] = await NonProductionNodesOnDemandCheck().run(context(eks()))

    # Two nodes all month: 1460 hours x (0.05 paid - 0.01 at worst).
    assert draft.monthly_cost.amount == Decimal("73.00")
    assert draft.monthly_saving.amount == Decimal("58.40")
    assert draft.environment is Environment.DEV
    fix = draft.fix_guidance
    assert "--capacity-type SPOT" in fix.cli and "--subnets subnet-1 subnet-2" in fix.cli
    assert "--labels 'team=a b'" in fix.cli  # a customer value is never shell
    assert fix.downtime_risk is DowntimeRisk.MEDIUM and fix.prerequisites


@pytest.mark.parametrize(
    "aws",
    [
        eks("acme-live"),
        eks("acme"),  # unknown environment
        eks("acme-dev", tags={"Environment": "production"}),
        eks(capacity="SPOT"),
        eks(nodes=1),
        eks(spot="0.06"),  # dearer than what is paid
        eks(on_demand={}),  # the Savings Plan is owed anyway
    ],
)
async def test_spot_is_not_advised(aws: FakeAws) -> None:
    assert await NonProductionNodesOnDemandCheck().run(context(aws)) == []


async def test_a_live_cluster_in_a_dev_account_stays_production() -> None:
    ctx = context(eks("shop-live"))
    ctx = CheckContext(**{**ctx.__dict__, "account_name": "acme-dev"})
    assert await NonProductionNodesOnDemandCheck().run(ctx) == []


async def test_the_bill_is_read_once_for_both_controls() -> None:
    aws = fargate()
    for key, handler in eks()._handlers.items():
        aws._handlers.setdefault(key, handler)
    aws.on("ecs", "list_clusters", {"clusterArns": [CLUSTER]})
    ctx = context(aws)
    assert await OversizedFargateServiceCheck().run(ctx)
    assert await NonProductionNodesOnDemandCheck().run(ctx)
    assert aws.count("get_cost_and_usage") == 2


@pytest.mark.parametrize(
    ("check", "aws"),
    [(OversizedFargateServiceCheck(), fargate()), (NonProductionNodesOnDemandCheck(), eks())],
)
async def test_a_refusal_is_a_failure_not_a_clean_result(check: Any, aws: FakeAws) -> None:
    aws.on("ce", "get_cost_and_usage", client_error("AccessDeniedException"))
    with pytest.raises(CheckFailedError) as raised:
        await check.run(context(aws))
    assert raised.value.code == "AccessDeniedException"


async def test_one_unreadable_region_keeps_what_the_others_proved() -> None:
    aws = fargate().on(
        "ecs", "list_clusters", client_error("AccessDeniedException"), region="us-east-1"
    )
    with pytest.raises(CheckFailedError) as raised:
        await OversizedFargateServiceCheck().run(context(aws, (REGION, "us-east-1")))
    assert len(raised.value.partial) == 1


@pytest.mark.parametrize(
    ("check", "aws"),
    [(OversizedFargateServiceCheck(), fargate()), (NonProductionNodesOnDemandCheck(), eks())],
)
async def test_requests_match_what_aws_accepts(check: Any, aws: FakeAws) -> None:
    await check.run(context(aws))
    session = botocore.session.get_session()
    for service, _, operation, params in aws.calls:
        model = session.get_service_model(service)
        [name] = [n for n in model.operation_names if xform_name(n) == operation]
        report = ParamValidator().validate(params, model.operation_model(name).input_shape)
        assert not report.has_errors(), f"{operation}: {report.generate_report()}"
