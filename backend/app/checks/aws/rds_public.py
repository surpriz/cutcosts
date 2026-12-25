"""AWS-05 - Publicly accessible RDS instance.

Default severity high: the instance has a public IP and a public DNS name, so
only its security groups stand between the database and the Internet; one
loose rule later and it is exposed.

Raised to critical when one of its security groups already lets the whole
Internet in on the database port: the database is reachable right now.
"""

from typing import Any

from app.checks.aws.client import AWS_CONFIG, AwsCaller, require_regions
from app.checks.aws.common import AwsCheck, tags_dict
from app.checks.aws.helpers import q
from app.checks.aws.pricing import CostEstimate, rds_monthly_cost
from app.checks.aws.security_groups import open_rules
from app.checks.engine.base import CheckContext, ControlSpec, FindingDraft, ResourceRef
from app.domain.enums import ActionType, DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance, IacSnippets
from app.domain.money import Money


class PublicRdsInstance(AwsCheck):
    spec = ControlSpec(
        id="AWS-05",
        provider="aws",
        title_en="Publicly accessible RDS instance",
        title_fr="Instance RDS publiquement accessible",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.PUBLIC_EXPOSURE,
        default_severity=Severity.HIGH,
    )
    per_region = True
    required_actions = (
        "rds:DescribeDBInstances",
        "ec2:DescribeSecurityGroups",
        "pricing:GetProducts",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        regions = require_regions(self.spec.id, context.regions)
        session = self.session(context)
        aws = self.caller()
        drafts: list[FindingDraft] = []
        for region in regions:
            async with session.client("rds", region_name=region, config=AWS_CONFIG) as rds:
                instances = await aws.collect(rds, "describe_db_instances", "DBInstances")
            public = [i for i in instances if i.get("PubliclyAccessible")]
            if not public:
                continue
            groups = await self._groups(aws, session, region, public)
            for instance in public:
                drafts.append(await self._draft(context, region, instance, groups))
        return drafts

    async def _groups(
        self, aws: AwsCaller, session: Any, region: str, instances: list[dict[str, Any]]
    ) -> dict[str, dict[str, Any]]:
        ids = sorted(
            {
                g["VpcSecurityGroupId"]
                for i in instances
                for g in i.get("VpcSecurityGroups", [])
                if g.get("VpcSecurityGroupId")
            }
        )
        if not ids:
            return {}
        async with session.client("ec2", region_name=region, config=AWS_CONFIG) as ec2:
            groups = await aws.collect(
                ec2, "describe_security_groups", "SecurityGroups", GroupIds=ids
            )
        return {g["GroupId"]: g for g in groups}

    async def _draft(
        self,
        context: CheckContext,
        region: str,
        instance: dict[str, Any],
        groups: dict[str, dict[str, Any]],
    ) -> FindingDraft:
        identifier = instance["DBInstanceIdentifier"]
        endpoint = instance.get("Endpoint") or {}
        port = endpoint.get("Port") or instance.get("DbInstancePort")
        group_ids = [g["VpcSecurityGroupId"] for g in instance.get("VpcSecurityGroups", [])]
        world_open = []
        if port:
            for group_id in group_ids:
                group = groups.get(group_id)
                if group and open_rules(group, {int(port): "database"}):
                    world_open.append(group_id)

        cost = await self._cost(context, region, instance)
        return FindingDraft(
            resource=ResourceRef(
                resource_id=instance.get("DBInstanceArn") or identifier,
                resource_type="rds_instance",
                region=region,
                name=identifier,
                tags=tags_dict(instance.get("TagList")) or None,
            ),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            severity=Severity.CRITICAL if world_open else None,
            evidence={
                "db_instance_identifier": identifier,
                "engine": instance.get("Engine"),
                "instance_class": instance.get("DBInstanceClass"),
                "status": instance.get("DBInstanceStatus"),
                "publicly_accessible": True,
                "endpoint": endpoint.get("Address"),
                "port": port,
                "security_groups": group_ids,
                "security_groups_open_to_internet_on_port": world_open,
                "cost": cost.basis,
            },
            fix_guidance=_guidance(identifier, region),
        )

    async def _cost(
        self, context: CheckContext, region: str, instance: dict[str, Any]
    ) -> CostEstimate:
        return await rds_monthly_cost(self.prices(context), region, instance)


def _guidance(identifier: str, region: str) -> FixGuidance:
    return FixGuidance(
        summary_en=f"Turn off public accessibility on the RDS instance {identifier} ({region}).",
        summary_fr=f"Désactiver l'accès public de l'instance RDS {identifier} ({region}).",
        why_en=(
            "The database has a public address: only its security groups stand between it "
            "and the Internet. Databases should only be reachable from inside the VPC."
        ),
        why_fr=(
            "La base a une adresse publique : seuls ses groupes de sécurité la séparent "
            "d'Internet. Une base de données ne doit être joignable que depuis le VPC."
        ),
        cli=(
            f"aws rds modify-db-instance --db-instance-identifier {q(identifier)} "
            f"--no-publicly-accessible --apply-immediately --region {q(region)}"
        ),
        iac=IacSnippets(
            terraform="publicly_accessible = false  # in the aws_db_instance resource",
            cloudformation="PubliclyAccessible: false  # in the AWS::RDS::DBInstance properties",
        ),
        downtime_risk=DowntimeRisk.MEDIUM,
        reversible=True,
        prerequisites=[
            "Check who connects from outside the VPC (developers, BI tools, partners) and give "
            "them a bastion, a VPN or Session Manager port forwarding first.",
        ],
        docs_url="https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_VPC.WorkingWithRDSInstanceinaVPC.html",
    )
