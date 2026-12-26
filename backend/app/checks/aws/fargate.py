"""Fargate services larger than their measured peak: AWS-21.

Default severity low: it costs money, it opens no hole.

A smaller size is advised only when two weeks of measurements prove it fits,
at the peak and not on average. Fargate Spot is deliberately not advised: AWS
publishes no price for it through its API, and nothing we can read tells
whether a service survives being stopped with two minutes' notice.
"""

import asyncio
from dataclasses import dataclass
from decimal import Decimal
from shlex import quote
from typing import Any

from app.checks.aws.client import AWS_CONFIG, AwsCaller, require_regions
from app.checks.aws.common import AwsCheck, tags_dict
from app.checks.aws.finops import OVERSIZED_FARGATE_SERVICE
from app.checks.aws.metrics import MIN_HOURS, hourly, window_start
from app.checks.aws.paid_usage import PaidUsage, paid_usage
from app.checks.aws.pricing import HOURS_PER_MONTH
from app.checks.engine.base import CheckContext, CheckFailedError, FindingDraft, ResourceRef
from app.domain.enums import DowntimeRisk
from app.domain.fix_guidance import FixGuidance, IacSnippets
from app.domain.money import Money

# Share of the new size the measured peak may reach. A CPU that is too small
# slows a task down, a memory that is too small kills it: more margin there.
MAX_CPU_USE = Decimal("0.80")
MAX_MEMORY_USE = Decimal("0.60")
MIN_MONTHLY_SAVING = Decimal("1")
DESCRIBE_SERVICES_LIMIT = 10
MAX_REVISIONS_READ = 30

# CPU units -> memory sizes in MiB that Fargate accepts with them.
SIZES: dict[int, tuple[int, ...]] = {
    256: (512, 1024, 2048),
    512: tuple(range(1024, 4096 + 1, 1024)),
    1024: tuple(range(2048, 8192 + 1, 1024)),
    2048: tuple(range(4096, 16384 + 1, 1024)),
    4096: tuple(range(8192, 30720 + 1, 1024)),
    8192: tuple(range(16384, 61440 + 1, 4096)),
    16384: tuple(range(32768, 122880 + 1, 8192)),
}
_DOCS = (
    "https://docs.aws.amazon.com/AmazonECS/latest/developerguide/"
    "task_definition_parameters.html#task_size"
)


@dataclass(frozen=True)
class Size:
    cpu: int  # CPU units, 1024 = 1 vCPU
    memory: int  # MiB

    def label(self) -> str:
        return f"{Decimal(self.cpu) / 1024:f} vCPU / {Decimal(self.memory) / 1024:f} GB"


@dataclass(frozen=True)
class Candidate:
    region: str
    cluster: str
    service: dict[str, Any]
    current: Size
    arm: bool
    tasks: Decimal
    peak_cpu: Decimal  # percent of the current size
    peak_memory: Decimal

    def monthly_cost(self, size: Size, paid: PaidUsage) -> Decimal | None:
        kind = "Fargate-ARM" if self.arm else "Fargate"
        vcpu = paid.unit_price(self.region, f"{kind}-vCPU-Hours:perCPU")
        gigabyte = paid.unit_price(self.region, f"{kind}-GB-Hours")
        if vcpu is None or gigabyte is None:
            return None
        hourly_cost = Decimal(size.cpu) / 1024 * vcpu + Decimal(size.memory) / 1024 * gigabyte
        return hourly_cost * HOURS_PER_MONTH * self.tasks


def smaller_size(current: Size, peak_cpu: Decimal, peak_memory: Decimal) -> Size | None:
    """The smallest size that holds the measured peaks, None if not smaller."""
    # A dimension already short of margin keeps its size: that changes nothing
    # for the service, and the other one may still be reduced.
    cpu_needed = min(current.cpu * peak_cpu / 100 / MAX_CPU_USE, Decimal(current.cpu))
    memory_needed = min(
        current.memory * peak_memory / 100 / MAX_MEMORY_USE, Decimal(current.memory)
    )
    for cpu, memories in SIZES.items():
        if cpu < cpu_needed or cpu > current.cpu:
            continue
        for memory in memories:
            if memory_needed <= memory <= current.memory:
                size = Size(cpu, memory)
                return size if size != current else None
    return None


class OversizedFargateServiceCheck(AwsCheck):
    spec = OVERSIZED_FARGATE_SERVICE
    required_actions = (
        "ecs:ListClusters",
        "ecs:ListServices",
        "ecs:DescribeServices",
        "ecs:DescribeTaskDefinition",
        "application-autoscaling:DescribeScalableTargets",
        "cloudwatch:GetMetricStatistics",
        "ce:GetCostAndUsage",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        aws = self.caller()
        regions = require_regions(self.spec.id, context.regions)
        found = await asyncio.gather(
            *(self._candidates(aws, context, region) for region in regions),
            return_exceptions=True,
        )
        candidates = [c for result in found if isinstance(result, list) for c in result]
        drafts = await self._priced(aws, context, candidates)
        for result in found:
            if isinstance(result, CheckFailedError):
                raise CheckFailedError(
                    self.spec.id, result.code, result.detail, partial=drafts
                ) from result
            if isinstance(result, BaseException):
                raise result
        return drafts

    async def _candidates(
        self, aws: AwsCaller, context: CheckContext, region: str
    ) -> list[Candidate]:
        session = self.session(context)
        found: list[Candidate] = []
        async with session.client("ecs", region_name=region, config=AWS_CONFIG) as ecs:
            services = await self._services(aws, ecs)
            if not services:
                return []
            async with (
                session.client(
                    "application-autoscaling", region_name=region, config=AWS_CONFIG
                ) as scaling,
                session.client("cloudwatch", region_name=region, config=AWS_CONFIG) as cloudwatch,
            ):
                targets = await aws.collect(
                    scaling, "describe_scalable_targets", "ScalableTargets", ServiceNamespace="ecs"
                )
                # A smaller task would make these add tasks: the saving is not known.
                scaled = {t["ResourceId"] for t in targets if t["MaxCapacity"] > t["MinCapacity"]}
                for cluster, service in services:
                    if f"service/{cluster}/{service['serviceName']}" in scaled:
                        continue
                    candidate = await self._measure(aws, ecs, cloudwatch, region, cluster, service)
                    if candidate is not None:
                        found.append(candidate)
        return found

    async def _services(self, aws: AwsCaller, ecs: Any) -> list[tuple[str, dict[str, Any]]]:
        """Running services billed as plain Fargate, with the name of their cluster."""
        kept: list[tuple[str, dict[str, Any]]] = []
        clusters: list[str] = await _names(aws, ecs, "list_clusters", "clusterArns")
        for cluster_arn in clusters:
            arns = await _names(aws, ecs, "list_services", "serviceArns", cluster=cluster_arn)
            for start in range(0, len(arns), DESCRIBE_SERVICES_LIMIT):
                answer = await aws.require(
                    ecs,
                    "describe_services",
                    cluster=cluster_arn,
                    services=arns[start : start + DESCRIBE_SERVICES_LIMIT],
                    include=["TAGS"],
                )
                kept += [
                    (cluster_arn.rsplit("/", 1)[-1], service)
                    for service in answer.get("services", [])
                    if _is_plain_fargate(service) and service.get("runningCount", 0) > 0
                ]
        return kept

    async def _measure(
        self,
        aws: AwsCaller,
        ecs: Any,
        cloudwatch: Any,
        region: str,
        cluster: str,
        service: dict[str, Any],
    ) -> Candidate | None:
        definition = await self._steady_definition(aws, ecs, service["taskDefinition"])
        if definition is None:
            return None
        current = Size(int(definition["cpu"]), int(definition["memory"]))
        dimensions = {"ClusterName": cluster, "ServiceName": service["serviceName"]}
        statistics = ("Maximum", "SampleCount")
        cpu = await hourly(aws, cloudwatch, "AWS/ECS", "CPUUtilization", dimensions, statistics)
        memory = await hourly(
            aws, cloudwatch, "AWS/ECS", "MemoryUtilization", dimensions, statistics
        )
        if min(len(cpu), len(memory)) < MIN_HOURS:
            return None  # unknown is not idle
        # Each running task sends one sample a minute.
        average_tasks = Decimal(str(sum(p["SampleCount"] for p in cpu))) / (60 * len(cpu))
        candidate = Candidate(
            region=region,
            cluster=cluster,
            service=service,
            current=current,
            arm=definition.get("runtimePlatform", {}).get("cpuArchitecture") == "ARM64",
            tasks=min(average_tasks, Decimal(service["runningCount"])),
            peak_cpu=Decimal(str(max(p["Maximum"] for p in cpu))),
            peak_memory=Decimal(str(max(p["Maximum"] for p in memory))),
        )
        fits = smaller_size(current, candidate.peak_cpu, candidate.peak_memory)
        return candidate if fits else None

    async def _steady_definition(self, aws: AwsCaller, ecs: Any, arn: str) -> dict[str, Any] | None:
        """The current task definition, if its size did not change over the window.

        Usage is a percentage of the size: with two sizes, it means nothing.
        """
        since = window_start()
        family, _, revision = arn.rpartition(":")
        current: dict[str, Any] | None = None
        for number in range(int(revision), max(int(revision) - MAX_REVISIONS_READ, 0), -1):
            # Only the size, platform and date are read. The answer also holds
            # environment variables: they are never kept.
            answer = await aws.call(
                ecs,
                "describe_task_definition",
                absent=("ClientException",),  # deleted revision
                taskDefinition=f"{family}:{number}",
            )
            if answer is None:
                return None
            definition = answer["taskDefinition"]
            size = (definition.get("cpu"), definition.get("memory"))
            if None in size or _is_windows(definition):
                return None
            if current is None:
                current = definition
            elif size != (current["cpu"], current["memory"]):
                return None
            if definition["registeredAt"] <= since or number == 1:
                return current
        return None

    async def _priced(
        self, aws: AwsCaller, context: CheckContext, candidates: list[Candidate]
    ) -> list[FindingDraft]:
        if not candidates:
            return []
        paid = await paid_usage(context, aws, self.session(context))
        priced = []
        for candidate in candidates:
            target = smaller_size(candidate.current, candidate.peak_cpu, candidate.peak_memory)
            if target is None:
                continue
            cost = candidate.monthly_cost(candidate.current, paid)
            new_cost = candidate.monthly_cost(target, paid)
            if cost is None or new_cost is None:
                raise CheckFailedError(self.spec.id, "NoBilledPrice", candidate.region)
            priced.append((candidate, target, cost, cost - new_cost))
        share = paid.payable_share(saving for *_, saving in priced)
        return [
            _draft(candidate, target, cost, saving * share, paid)
            for candidate, target, cost, saving in priced
            if saving * share >= MIN_MONTHLY_SAVING
        ]


async def _names(aws: AwsCaller, client: Any, operation: str, key: str, **params: Any) -> list[str]:
    return [str(name) for name in await aws.collect(client, operation, key, **params)]


def _is_plain_fargate(service: dict[str, Any]) -> bool:
    if service.get("deploymentController", {}).get("type", "ECS") != "ECS":
        return False  # another tool deploys it: our command would not work
    providers = {s["capacityProvider"] for s in service.get("capacityProviderStrategy") or []}
    return providers == {"FARGATE"} or (not providers and service.get("launchType") == "FARGATE")


def _is_windows(definition: dict[str, Any]) -> bool:
    family = definition.get("runtimePlatform", {}).get("operatingSystemFamily", "LINUX")
    return str(family).startswith("WINDOWS")


def _draft(
    candidate: Candidate, target: Size, cost: Decimal, saving: Decimal, paid: PaidUsage
) -> FindingDraft:
    service = candidate.service
    return FindingDraft(
        resource=ResourceRef(
            resource_id=service["serviceArn"],
            resource_type="ecs_service",
            region=candidate.region,
            name=f"{candidate.cluster}/{service['serviceName']}",
            tags=tags_dict(service.get("tags"), "key", "value") or None,
        ),
        monthly_cost=Money(cost, paid.currency).rounded(),
        monthly_saving=Money(saving, paid.currency).rounded(),
        evidence={
            "current_size": candidate.current.label(),
            "proposed_size": target.label(),
            "peak_cpu_percent": str(candidate.peak_cpu.quantize(Decimal("0.1"))),
            "peak_memory_percent": str(candidate.peak_memory.quantize(Decimal("0.1"))),
            "average_tasks": str(candidate.tasks.quantize(Decimal("0.01"))),
            "days_measured": 14,
            "price": paid.evidence(),
        },
        fix_guidance=_guidance(candidate, target),
    )


def _guidance(candidate: Candidate, target: Size) -> FixGuidance:
    service = candidate.service
    name = service["serviceName"]
    region = quote(candidate.region)
    family = service["taskDefinition"].rsplit("/", 1)[-1].rpartition(":")[0]
    behind_load_balancer = bool(service.get("loadBalancers"))
    cpu, memory = f"{candidate.peak_cpu:.0f}", f"{candidate.peak_memory:.0f}"
    prerequisites = [
        "Check that no monthly or yearly job needs more than the last 14 days did",
        "If containers set their own cpu or memory in the task definition, lower them to fit",
        "Java and Node.js derive their heap from the memory size: check heap settings",
    ]
    if not behind_load_balancer:
        prerequisites.insert(0, "Wait until no job is running: the deployment replaces the task")
    return FixGuidance(
        summary_en=(
            f"Reduce the Fargate service {name} ({candidate.region}) from "
            f"{candidate.current.label()} to {target.label()}."
        ),
        summary_fr=(
            f"Réduire le service Fargate {name} ({candidate.region}) de "
            f"{candidate.current.label()} à {target.label()}."
        ),
        why_en=(
            f"Over 14 days, the service never used more than {cpu}% of its CPU and {memory}% of "
            "its memory. Fargate bills the size reserved, not the size used."
        ),
        why_fr=(
            f"En 14 jours, le service n'a jamais dépassé {cpu} % de son CPU et {memory} % de sa "
            "mémoire. Fargate facture la taille réservée, pas la taille utilisée."
        ),
        cli=(
            f"aws ecs describe-task-definition --task-definition {quote(family)} "
            f"--region {region} --query taskDefinition --output json | jq "
            "'del(.taskDefinitionArn, .revision, .status, .requiresAttributes, .compatibilities, "
            ".registeredAt, .registeredBy, .deregisteredAt) "
            f'| .cpu = "{target.cpu}" | .memory = "{target.memory}"\' > task-definition.json && '
            "aws ecs register-task-definition --cli-input-json file://task-definition.json "
            f"--region {region} && "
            f"aws ecs update-service --cluster {quote(candidate.cluster)} --service {quote(name)} "
            f"--task-definition {quote(family)} --region {region}"
        ),
        iac=IacSnippets(terraform=f"cpu    = {target.cpu}\nmemory = {target.memory}"),
        # Behind a load balancer the new task starts before the old one stops.
        # A worker is cut in the middle of what it was doing.
        downtime_risk=DowntimeRisk.LOW if behind_load_balancer else DowntimeRisk.MEDIUM,
        reversible=True,
        prerequisites=prerequisites,
        docs_url=_DOCS,
    )
