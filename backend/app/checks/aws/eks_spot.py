"""Non-production EKS nodes not using Spot: AWS-22.

Default severity low: it costs money, it opens no hole.

Never advised in production, nor when the environment is unknown: AWS can take
a Spot node back with two minutes' notice. The saving compares what the bill
shows for these nodes with the highest Spot price of the last 14 days.

Fewer or smaller nodes are deliberately not advised: that depends on the
memory pods reserve, which the AWS API does not show. A low CPU proves nothing.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from shlex import quote
from typing import Any

from app.checks.aws.client import AWS_CONFIG, AwsCaller, require_regions
from app.checks.aws.common import AwsCheck
from app.checks.aws.finops import NON_PRODUCTION_NODES_ON_DEMAND
from app.checks.aws.metrics import hourly, window_start
from app.checks.aws.paid_usage import WINDOW_HOURS, PaidUsage, paid_usage
from app.checks.aws.pricing import HOURS_PER_MONTH
from app.checks.engine.base import CheckContext, CheckFailedError, FindingDraft, ResourceRef
from app.domain.enums import DowntimeRisk, Environment
from app.domain.environment import infer_environment
from app.domain.fix_guidance import FixGuidance, IacSnippets
from app.domain.money import Money

NON_PRODUCTION = frozenset({Environment.DEV, Environment.STAGING})
# With a single node, losing it stops the whole cluster.
MIN_NODES = 2
MIN_MONTHLY_SAVING = Decimal("1")
_DOCS = (
    "https://docs.aws.amazon.com/eks/latest/userguide/"
    "managed-node-groups.html#managed-node-group-capacity-types"
)


@dataclass(frozen=True)
class NodeGroup:
    region: str
    cluster: str
    detail: dict[str, Any]
    environment: Environment
    instance_type: str
    monthly_hours: Decimal
    spot_price: Decimal  # USD per hour, highest of the window


def cluster_environment(
    tags: dict[str, Any], cluster: str, nodegroup: str, account_name: str
) -> Environment:
    """What the cluster says of itself first: a "dev" account may hold a live cluster."""
    for name in (cluster, nodegroup):
        found = infer_environment(tags, None, name)
        if found is not Environment.UNKNOWN:
            return found
    return infer_environment(None, account_name)


class NonProductionNodesOnDemandCheck(AwsCheck):
    spec = NON_PRODUCTION_NODES_ON_DEMAND
    required_actions = (
        "eks:ListClusters",
        "eks:DescribeCluster",
        "eks:ListNodegroups",
        "eks:DescribeNodegroup",
        "ec2:DescribeInstances",
        "ec2:DescribeSpotPriceHistory",
        "cloudwatch:GetMetricStatistics",
        "ce:GetCostAndUsage",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        aws = self.caller()
        regions = require_regions(self.spec.id, context.regions)
        found = await asyncio.gather(
            *(self._node_groups(aws, context, region) for region in regions),
            return_exceptions=True,
        )
        groups = [group for result in found if isinstance(result, list) for group in result]
        drafts = await self._priced(aws, context, groups)
        for result in found:
            if isinstance(result, CheckFailedError):
                raise CheckFailedError(
                    self.spec.id, result.code, result.detail, partial=drafts
                ) from result
            if isinstance(result, BaseException):
                raise result
        return drafts

    async def _node_groups(
        self, aws: AwsCaller, context: CheckContext, region: str
    ) -> list[NodeGroup]:
        session = self.session(context)
        kept: list[NodeGroup] = []
        async with session.client("eks", region_name=region, config=AWS_CONFIG) as eks:
            for cluster in await _names(aws, eks, "list_clusters", "clusters"):
                answer = await aws.require(eks, "describe_cluster", name=cluster)
                cluster_tags = answer["cluster"].get("tags") or {}
                for name in await _names(
                    aws, eks, "list_nodegroups", "nodegroups", clusterName=cluster
                ):
                    answer = await aws.require(
                        eks, "describe_nodegroup", clusterName=cluster, nodegroupName=name
                    )
                    detail = answer["nodegroup"]
                    environment = cluster_environment(
                        {**cluster_tags, **(detail.get("tags") or {})},
                        cluster,
                        name,
                        context.account_name,
                    )
                    if environment not in NON_PRODUCTION or not _could_be_spot(detail):
                        continue
                    group = await self._measure(aws, session, region, cluster, detail, environment)
                    if group is not None:
                        kept.append(group)
        return kept

    async def _measure(
        self,
        aws: AwsCaller,
        session: Any,
        region: str,
        cluster: str,
        detail: dict[str, Any],
        environment: Environment,
    ) -> NodeGroup | None:
        async with (
            session.client("ec2", region_name=region, config=AWS_CONFIG) as ec2,
            session.client("cloudwatch", region_name=region, config=AWS_CONFIG) as cloudwatch,
        ):
            reservations = await aws.collect(
                ec2,
                "describe_instances",
                "Reservations",
                Filters=[
                    {"Name": "tag:eks:cluster-name", "Values": [cluster]},
                    {"Name": "tag:eks:nodegroup-name", "Values": [detail["nodegroupName"]]},
                    {"Name": "instance-state-name", "Values": ["running"]},
                ],
            )
            instances = [i for r in reservations for i in r.get("Instances", [])]
            types = {i["InstanceType"] for i in instances}
            if len(instances) < MIN_NODES or len(types) != 1:
                return None
            instance_type = types.pop()
            # Hours really run by the nodes still there: a node replaced last
            # week counts for less than it cost, never for more.
            hours = 0
            for instance in instances:
                hours += len(
                    await hourly(
                        aws,
                        cloudwatch,
                        "AWS/EC2",
                        "CPUUtilization",
                        {"InstanceId": instance["InstanceId"]},
                        ("Average",),
                    )
                )
            history = await aws.collect(
                ec2,
                "describe_spot_price_history",
                "SpotPriceHistory",
                InstanceTypes=[instance_type],
                ProductDescriptions=["Linux/UNIX"],
                StartTime=window_start(),
            )
        if not hours or not history:
            return None
        return NodeGroup(
            region=region,
            cluster=cluster,
            detail=detail,
            environment=environment,
            instance_type=instance_type,
            monthly_hours=Decimal(hours) / WINDOW_HOURS * HOURS_PER_MONTH,
            spot_price=max(Decimal(entry["SpotPrice"]) for entry in history),
        )

    async def _priced(
        self, aws: AwsCaller, context: CheckContext, groups: list[NodeGroup]
    ) -> list[FindingDraft]:
        if not groups:
            return []
        paid = await paid_usage(context, aws, self.session(context))
        priced = []
        # Hours billed as reserved instances are owed anyway: not counted here.
        left: dict[tuple[str, str], Decimal] = {}
        for group in groups:
            usage_type = f"BoxUsage:{group.instance_type}"
            price = paid.unit_price(group.region, usage_type)
            if price is None:
                continue
            key = (group.region, usage_type)
            available = left.get(key, paid.monthly_quantity(*key))
            hours = min(group.monthly_hours, available)
            left[key] = available - hours
            priced.append((group, hours, hours * price))
        # What stops is the whole on-demand cost; the Spot nodes are then paid for.
        share = paid.payable_share(cost for *_, cost in priced)
        drafts = []
        for group, hours, cost in priced:
            saving = cost * share - hours * group.spot_price
            if saving >= MIN_MONTHLY_SAVING and paid.currency == "USD":
                drafts.append(_draft(group, hours, cost, saving, paid))
        return drafts


async def _names(aws: AwsCaller, client: Any, operation: str, key: str, **params: Any) -> list[str]:
    return [str(name) for name in await aws.collect(client, operation, key, **params)]


def _could_be_spot(detail: dict[str, Any]) -> bool:
    created: datetime = detail["createdAt"]
    return (
        detail.get("capacityType", "ON_DEMAND") == "ON_DEMAND"
        and detail.get("status") == "ACTIVE"
        and created <= window_start()
        and not str(detail.get("amiType", "")).startswith("WINDOWS")
    )


def _draft(
    group: NodeGroup, hours: Decimal, cost: Decimal, saving: Decimal, paid: PaidUsage
) -> FindingDraft:
    return FindingDraft(
        resource=ResourceRef(
            resource_id=group.detail["nodegroupArn"],
            resource_type="eks_nodegroup",
            region=group.region,
            name=f"{group.cluster}/{group.detail['nodegroupName']}",
            tags=group.detail.get("tags") or None,
        ),
        monthly_cost=Money(cost, paid.currency).rounded(),
        monthly_saving=Money(saving, paid.currency).rounded(),
        evidence={
            "instance_type": group.instance_type,
            "node_hours_per_month": str(hours.quantize(Decimal("1"))),
            "highest_spot_price": str(group.spot_price),
            "days_measured": 14,
            "price": paid.evidence(),
        },
        fix_guidance=_guidance(group),
        environment=group.environment,
    )


def _guidance(group: NodeGroup) -> FixGuidance:
    detail = group.detail
    name = detail["nodegroupName"]
    new_name = f"{name[:58]}-spot"
    region = quote(group.region)
    target = f"--cluster-name {quote(group.cluster)} --nodegroup-name"
    scaling = detail.get("scalingConfig", {})
    options = [
        f"--instance-types {quote(group.instance_type)}",
        f"--scaling-config minSize={scaling.get('minSize', 1)},"
        f"maxSize={scaling.get('maxSize', 1)},desiredSize={scaling.get('desiredSize', 1)}",
        "--subnets " + " ".join(quote(subnet) for subnet in detail.get("subnets", [])),
        f"--node-role {quote(detail.get('nodeRole', ''))}",
    ]
    template = detail.get("launchTemplate")
    if template:
        options.append(
            "--launch-template "
            + quote(f"id={template.get('id', '')},version={template.get('version', '')}")
        )
    if detail.get("amiType", "CUSTOM") != "CUSTOM":
        options.append(f"--ami-type {quote(detail['amiType'])}")
    if detail.get("labels"):
        pairs = ",".join(f"{key}={value}" for key, value in detail["labels"].items())
        options.append(f"--labels {quote(pairs)}")
    prerequisites = [
        "Confirm that this cluster serves no production traffic",
        "Check that every workload restarts on its own and that none keeps data on its node",
        "AWS can take a Spot node back with 2 minutes' notice: add other instance types of the "
        "same size to --instance-types to make it rarer",
        "Point kubectl at the cluster first: aws eks update-kubeconfig "
        f"--name {quote(group.cluster)} --region {region}",
    ]
    if detail.get("taints"):
        prerequisites.append("Copy the taints of the current node group to the new one")
    return FixGuidance(
        summary_en=(
            f"Move the nodes of {group.cluster}/{name} ({group.region}), a non-production "
            "cluster, to Spot."
        ),
        summary_fr=(
            f"Passer en Spot les nœuds de {group.cluster}/{name} ({group.region}), un cluster "
            "hors production."
        ),
        why_en=(
            f"These {group.instance_type} nodes run all the time without Spot. AWS sells the same "
            "machines cheaper when it may take them back, which a test environment can accept."
        ),
        why_fr=(
            f"Ces nœuds {group.instance_type} tournent en continu sans Spot. AWS vend les mêmes "
            "machines moins cher s'il peut les reprendre, ce qu'un environnement de test peut "
            "accepter."
        ),
        cli=(
            f"aws eks create-nodegroup {target} {quote(new_name)} --capacity-type SPOT "
            f"{' '.join(options)} --region {region} && "
            f"aws eks wait nodegroup-active {target} {quote(new_name)} --region {region} && "
            f"kubectl drain -l eks.amazonaws.com/nodegroup={quote(name)} "
            "--ignore-daemonsets --delete-emptydir-data && "
            f"aws eks delete-nodegroup {target} {quote(name)} --region {region}"
        ),
        iac=IacSnippets(terraform='capacity_type = "SPOT"'),
        downtime_risk=DowntimeRisk.MEDIUM,
        reversible=True,
        prerequisites=prerequisites,
        docs_url=_DOCS,
    )
