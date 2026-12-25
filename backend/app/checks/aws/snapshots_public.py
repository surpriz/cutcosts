"""AWS-02 - Public EBS or RDS snapshot.

Default severity critical: any AWS account in the world can copy a public
snapshot and restore the whole disk or database, with everything on it.
There is no legitimate reason to keep a snapshot of your own data public.

EBS: snapshots owned by the account and restorable by "all".
RDS: manual DB snapshots and cluster snapshots whose ``restore`` attribute
contains "all" (automated snapshots cannot be shared).
"""

from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.checks.aws.client import AWS_CONFIG, AwsCaller, require_regions
from app.checks.aws.common import AwsCheck, name_from_tags, tags_dict
from app.checks.aws.helpers import q
from app.checks.aws.pricing import Component, CostEstimate, combine
from app.checks.engine.base import CheckContext, ControlSpec, FindingDraft, ResourceRef
from app.domain.enums import ActionType, DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

_WHY_EN = (
    "Any AWS account in the world can copy this snapshot and restore the full disk or "
    "database it contains."
)
_WHY_FR = (
    "N'importe quel compte AWS dans le monde peut copier ce snapshot et restaurer "
    "l'intégralité du disque ou de la base qu'il contient."
)
_PREREQUISITES = [
    "If another of your AWS accounts restores this snapshot, share it with that account "
    "id instead of making it public.",
    "Assume the content has already been copied: rotate any secret it may contain.",
]


class PublicSnapshot(AwsCheck):
    spec = ControlSpec(
        id="AWS-02",
        provider="aws",
        title_en="Public EBS or RDS snapshot",
        title_fr="Snapshot EBS ou RDS public",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.PUBLIC_EXPOSURE,
        default_severity=Severity.CRITICAL,
    )
    per_region = True
    required_actions = (
        "ec2:DescribeSnapshots",
        "rds:DescribeDBSnapshots",
        "rds:DescribeDBSnapshotAttributes",
        "rds:DescribeDBClusterSnapshots",
        "rds:DescribeDBClusterSnapshotAttributes",
        "pricing:GetProducts",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        regions = require_regions(self.spec.id, context.regions)
        session = self.session(context)
        aws = self.caller()
        drafts: list[FindingDraft] = []
        for region in regions:
            drafts.extend(await self._ebs(context, aws, session, region))
            drafts.extend(await self._rds(context, aws, session, region))
        return drafts

    async def _ebs(
        self, context: CheckContext, aws: AwsCaller, session: Any, region: str
    ) -> list[FindingDraft]:
        async with session.client("ec2", region_name=region, config=AWS_CONFIG) as ec2:
            snapshots = await aws.collect(
                ec2,
                "describe_snapshots",
                "Snapshots",
                OwnerIds=["self"],
                RestorableByUserIds=["all"],
            )
        drafts = []
        price, price_reason = await self.prices(context).ebs_snapshot_gb_month(region)
        for snap in snapshots:
            snapshot_id = snap["SnapshotId"]
            tags = tags_dict(snap.get("Tags"))
            size = snap.get("VolumeSize")
            cost = combine(
                [
                    Component(
                        "EBS snapshot storage",
                        Decimal(size) if size is not None else None,
                        "GB-month",
                        price,
                        missing_reason=price_reason if size is not None else "size unknown",
                    )
                ],
                note="Upper bound: full volume size, snapshots are billed on changed blocks",
            )
            drafts.append(
                _draft(
                    ResourceRef(
                        resource_id=snapshot_id,
                        resource_type="ebs_snapshot",
                        region=region,
                        name=name_from_tags(tags),
                        tags=tags or None,
                    ),
                    cost,
                    {
                        "kind": "ebs",
                        "snapshot_id": snapshot_id,
                        "volume_id": snap.get("VolumeId"),
                        "volume_size_gb": size,
                        "encrypted": snap.get("Encrypted"),
                        "start_time": _iso(snap.get("StartTime")),
                        "restorable_by": "all",
                    },
                    FixGuidance(
                        summary_en=f"Make the EBS snapshot {snapshot_id} ({region}) private.",
                        summary_fr=f"Rendre privé le snapshot EBS {snapshot_id} ({region}).",
                        why_en=_WHY_EN,
                        why_fr=_WHY_FR,
                        cli=(
                            f"aws ec2 modify-snapshot-attribute --snapshot-id {q(snapshot_id)} "
                            "--attribute createVolumePermission --operation-type remove "
                            f"--group-names all --region {q(region)}"
                        ),
                        downtime_risk=DowntimeRisk.NONE,
                        reversible=True,
                        prerequisites=[
                            *_PREREQUISITES,
                            "To prevent it in the whole region: aws ec2 "
                            "enable-snapshot-block-public-access --state block-all-sharing "
                            f"--region {q(region)}",
                        ],
                        docs_url="https://docs.aws.amazon.com/ebs/latest/userguide/ebs-modifying-snapshot-permissions.html",
                    ),
                )
            )
        return drafts

    async def _rds(
        self, context: CheckContext, aws: AwsCaller, session: Any, region: str
    ) -> list[FindingDraft]:
        drafts: list[FindingDraft] = []
        async with session.client("rds", region_name=region, config=AWS_CONFIG) as rds:
            instance_snaps = await aws.collect(
                rds, "describe_db_snapshots", "DBSnapshots", SnapshotType="manual"
            )
            public_instance_snaps = []
            for snap in instance_snaps:
                attrs = await aws.require(
                    rds,
                    "describe_db_snapshot_attributes",
                    DBSnapshotIdentifier=snap["DBSnapshotIdentifier"],
                )
                if _restorable_by_all(attrs.get("DBSnapshotAttributesResult", {})):
                    public_instance_snaps.append(snap)

            cluster_snaps = await aws.collect(
                rds, "describe_db_cluster_snapshots", "DBClusterSnapshots", SnapshotType="manual"
            )
            public_cluster_snaps = []
            for snap in cluster_snaps:
                attrs = await aws.require(
                    rds,
                    "describe_db_cluster_snapshot_attributes",
                    DBClusterSnapshotIdentifier=snap["DBClusterSnapshotIdentifier"],
                )
                if _restorable_by_all(attrs.get("DBClusterSnapshotAttributesResult", {})):
                    public_cluster_snaps.append(snap)

        if public_instance_snaps:
            price, price_reason = await self.prices(context).rds_backup_gb_month(region)
        for snap in public_instance_snaps:
            identifier = snap["DBSnapshotIdentifier"]
            size = snap.get("AllocatedStorage")
            cost = combine(
                [
                    Component(
                        "RDS snapshot storage",
                        Decimal(size) if size is not None else None,
                        "GB-month",
                        price,
                        missing_reason=price_reason if size is not None else "size unknown",
                    )
                ],
                note=(
                    "Upper bound: allocated storage; backup storage up to the database "
                    "size is free"
                ),
            )
            drafts.append(
                _draft(
                    ResourceRef(
                        resource_id=snap.get("DBSnapshotArn") or identifier,
                        resource_type="rds_snapshot",
                        region=region,
                        name=identifier,
                        tags=tags_dict(snap.get("TagList")) or None,
                    ),
                    cost,
                    {
                        "kind": "rds",
                        "snapshot_identifier": identifier,
                        "db_instance_identifier": snap.get("DBInstanceIdentifier"),
                        "engine": snap.get("Engine"),
                        "allocated_storage_gb": size,
                        "encrypted": snap.get("Encrypted"),
                        "created_at": _iso(snap.get("SnapshotCreateTime")),
                        "restorable_by": "all",
                    },
                    _rds_guidance(identifier, region, cluster=False),
                )
            )

        for snap in public_cluster_snaps:
            identifier = snap["DBClusterSnapshotIdentifier"]
            drafts.append(
                _draft(
                    ResourceRef(
                        resource_id=snap.get("DBClusterSnapshotArn") or identifier,
                        resource_type="rds_cluster_snapshot",
                        region=region,
                        name=identifier,
                        tags=tags_dict(snap.get("TagList")) or None,
                    ),
                    CostEstimate.unavailable(
                        "Aurora cluster snapshot size is not exposed by the API"
                    ),
                    {
                        "kind": "rds_cluster",
                        "snapshot_identifier": identifier,
                        "db_cluster_identifier": snap.get("DBClusterIdentifier"),
                        "engine": snap.get("Engine"),
                        "encrypted": snap.get("StorageEncrypted"),
                        "created_at": _iso(snap.get("SnapshotCreateTime")),
                        "restorable_by": "all",
                    },
                    _rds_guidance(identifier, region, cluster=True),
                )
            )
        return drafts


def _restorable_by_all(result: dict[str, Any]) -> bool:
    for attribute in result.get(
        "DBSnapshotAttributes", result.get("DBClusterSnapshotAttributes", [])
    ):
        if attribute.get("AttributeName") == "restore" and "all" in attribute.get(
            "AttributeValues", []
        ):
            return True
    return False


def _draft(
    resource: ResourceRef, cost: CostEstimate, evidence: dict[str, Any], guidance: FixGuidance
) -> FindingDraft:
    return FindingDraft(
        resource=resource,
        monthly_cost=cost.money,
        monthly_saving=Money.zero(cost.money.currency),
        evidence={**evidence, "cost": cost.basis},
        fix_guidance=guidance,
    )


def _rds_guidance(identifier: str, region: str, cluster: bool) -> FixGuidance:
    if cluster:
        cli = (
            "aws rds modify-db-cluster-snapshot-attribute "
            f"--db-cluster-snapshot-identifier {q(identifier)} --attribute-name restore "
            f"--values-to-remove all --region {q(region)}"
        )
        label_en, label_fr = "Aurora cluster snapshot", "snapshot de cluster Aurora"
    else:
        cli = (
            f"aws rds modify-db-snapshot-attribute --db-snapshot-identifier {q(identifier)} "
            f"--attribute-name restore --values-to-remove all --region {q(region)}"
        )
        label_en, label_fr = "RDS snapshot", "snapshot RDS"
    return FixGuidance(
        summary_en=f"Make the {label_en} {identifier} ({region}) private.",
        summary_fr=f"Rendre privé le {label_fr} {identifier} ({region}).",
        why_en=_WHY_EN,
        why_fr=_WHY_FR,
        cli=cli,
        downtime_risk=DowntimeRisk.NONE,
        reversible=True,
        prerequisites=list(_PREREQUISITES),
        docs_url="https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_ShareSnapshot.html",
    )


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.isoformat(timespec="seconds")
    return None if value is None else str(value)
