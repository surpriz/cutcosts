"""AWS-11 - Unencrypted EBS volume or RDS database.

Default severity medium: unencrypted storage is mostly a compliance gap (NIS2,
ISO 27001, customer questionnaires); it turns into a leak only when a disk or a
snapshot gets out, which AWS-02 already watches.
"""

from decimal import Decimal
from typing import Any

from app.checks.aws.client import AWS_CONFIG, require_regions
from app.checks.aws.common import AwsCheck
from app.checks.aws.helpers import q
from app.checks.aws.pricing import Component, CostEstimate, combine
from app.checks.aws.rds_public import PublicRdsInstance
from app.checks.engine.base import CheckContext, ControlSpec, FindingDraft, ResourceRef
from app.domain.enums import ActionType, DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

EBS_RESOURCE_TYPE = "ebs_volume"
RDS_RESOURCE_TYPE = "rds_instance"


def _tags(items: list[dict[str, Any]] | None) -> dict[str, str] | None:
    if not items:
        return None
    return {item["Key"]: item.get("Value", "") for item in items if "Key" in item}


class UnencryptedStorageCheck(AwsCheck):
    spec = ControlSpec(
        id="AWS-11",
        provider="aws",
        title_en="Unencrypted EBS volume or RDS database",
        title_fr="Volume EBS ou base RDS non chiffré",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.ENCRYPTION,
        default_severity=Severity.MEDIUM,
    )
    required_actions = ("ec2:DescribeVolumes", "rds:DescribeDBInstances", "pricing:GetProducts")

    def __init__(self) -> None:
        # Same RDS price as AWS-05, from the same per-scan price book.
        self._rds_pricing = PublicRdsInstance()

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        aws = self.caller()
        session = self.session(context)
        drafts: list[FindingDraft] = []
        for region in require_regions(self.spec.id, context.regions):
            async with session.client("ec2", region_name=region, config=AWS_CONFIG) as ec2:
                volumes = await aws.collect(
                    ec2,
                    "describe_volumes",
                    "Volumes",
                    Filters=[{"Name": "encrypted", "Values": ["false"]}],
                )
            async with session.client("rds", region_name=region, config=AWS_CONFIG) as rds:
                instances = await aws.collect(rds, "describe_db_instances", "DBInstances")
            # The filter is a server-side shortcut; the flag is checked again.
            for volume in volumes:
                if not volume.get("Encrypted"):
                    drafts.append(await self._volume(context, region, volume))
            for db in instances:
                if not db.get("StorageEncrypted"):
                    drafts.append(await self._database(context, region, db))
        return drafts

    async def _volume_cost(
        self, context: CheckContext, region: str, size: int, volume_type: str
    ) -> CostEstimate:
        price, reason = await self.prices(context).ebs_volume_gb_month(region, volume_type)
        note = "On-demand list price"
        if volume_type in {"io1", "io2", "gp3"}:
            note += "; provisioned IOPS and throughput above the baseline not included"
        return combine(
            [
                Component(
                    f"{volume_type} storage",
                    Decimal(size),
                    "GB-month",
                    price,
                    missing_reason=reason,
                )
            ],
            note=note,
        )

    async def _volume(
        self, context: CheckContext, region: str, volume: dict[str, Any]
    ) -> FindingDraft:
        volume_id = volume["VolumeId"]
        size = int(volume.get("Size") or 0)
        volume_type = volume.get("VolumeType") or "gp2"
        attachments = [a.get("InstanceId") for a in volume.get("Attachments", [])]
        tags = _tags(volume.get("Tags"))
        cost = await self._volume_cost(context, region, size, volume_type)
        r = q(region)
        guidance = FixGuidance(
            summary_en=f"Replace EBS volume {volume_id} ({region}) with an encrypted copy.",
            summary_fr=f"Remplacer le volume EBS {volume_id} ({region}) par une copie chiffrée.",
            why_en=(
                "An EBS volume cannot be encrypted in place. Unencrypted disks fail most "
                "security questionnaires and audits, and expose data if a snapshot is shared "
                "by mistake. Encryption has no extra cost."
            ),
            why_fr=(
                "Un volume EBS ne se chiffre pas sur place. Un disque non chiffré fait échouer "
                "la plupart des questionnaires sécurité et des audits, et expose les données si "
                "un snapshot est partagé par erreur. Le chiffrement ne coûte rien de plus."
            ),
            cli=(
                f"aws ec2 create-snapshot --volume-id {volume_id} --region {r} "
                '--description "before encryption"\n'
                "aws ec2 copy-snapshot --source-snapshot-id <snapshot-id> "
                f"--source-region {r} --region {r} --encrypted\n"
                "aws ec2 create-volume --snapshot-id <encrypted-snapshot-id> "
                f"--availability-zone {q(volume.get('AvailabilityZone') or region)} "
                f"--volume-type {q(volume_type)} --region {r}\n"
                "# Swap the volumes, then make every new volume encrypted:\n"
                f"aws ec2 enable-ebs-encryption-by-default --region {r}"
            ),
            downtime_risk=DowntimeRisk.MEDIUM if attachments else DowntimeRisk.NONE,
            reversible=False,
            prerequisites=[
                "Keep the snapshot of the original volume until the encrypted copy is checked.",
                "Swapping an attached volume needs the instance stopped: plan a window.",
            ],
            docs_url="https://docs.aws.amazon.com/ebs/latest/userguide/ebs-encryption.html",
        )
        return FindingDraft(
            resource=ResourceRef(
                resource_id=volume_id,
                resource_type=EBS_RESOURCE_TYPE,
                region=region,
                name=(tags or {}).get("Name"),
                tags=tags,
            ),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={
                "encrypted": False,
                "size_gb": size,
                "volume_type": volume_type,
                "state": volume.get("State"),
                "attached_instances": attachments,
                "cost": cost.basis,
            },
            fix_guidance=guidance,
        )

    async def _database(
        self, context: CheckContext, region: str, db: dict[str, Any]
    ) -> FindingDraft:
        cost = await self._rds_pricing._cost(context, region, db)
        db_id = db["DBInstanceIdentifier"]
        r = q(region)
        name = q(db_id)
        cluster = db.get("DBClusterIdentifier")
        guidance = FixGuidance(
            summary_en=f"Move RDS database {db_id} ({region}) to an encrypted copy.",
            summary_fr=f"Migrer la base RDS {db_id} ({region}) vers une copie chiffrée.",
            why_en=(
                "RDS storage cannot be encrypted after creation. Unencrypted databases fail "
                "most audits and questionnaires (NIS2, ISO 27001, SOC 2) and expose data in "
                "every snapshot and backup."
            ),
            why_fr=(
                "Le stockage RDS ne se chiffre pas après création. Une base non chiffrée fait "
                "échouer la plupart des audits et questionnaires (NIS2, ISO 27001, SOC 2) et "
                "expose les données dans chaque snapshot et sauvegarde."
            ),
            cli=(
                f"aws rds create-db-snapshot --db-instance-identifier {name} "
                f"--db-snapshot-identifier {q(db_id + '-pre-encryption')} --region {r}\n"
                f"aws rds copy-db-snapshot --source-db-snapshot-identifier "
                f"{q(db_id + '-pre-encryption')} --target-db-snapshot-identifier "
                f"{q(db_id + '-encrypted')} --kms-key-id alias/aws/rds --region {r}\n"
                "aws rds restore-db-instance-from-db-snapshot --db-instance-identifier "
                f"{q(db_id + '-enc')} --db-snapshot-identifier {q(db_id + '-encrypted')} "
                f"--region {r}"
            ),
            downtime_risk=DowntimeRisk.HIGH,
            reversible=False,
            prerequisites=[
                "Keep the original instance and its snapshot until the application runs on "
                "the encrypted copy.",
                "Plan a write freeze or a replication-based cutover: writes made after the "
                "snapshot are not in the copy.",
            ]
            + (
                [f"Aurora: encrypt at cluster level (cluster {cluster}), not per instance."]
                if cluster
                else []
            ),
            docs_url="https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Overview.Encryption.html",
        )
        return FindingDraft(
            resource=ResourceRef(
                resource_id=db.get("DBInstanceArn") or db_id,
                resource_type=RDS_RESOURCE_TYPE,
                region=region,
                name=db_id,
                tags=_tags(db.get("TagList")),
            ),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={
                "storage_encrypted": False,
                "engine": db.get("Engine"),
                "instance_class": db.get("DBInstanceClass"),
                "allocated_storage_gb": db.get("AllocatedStorage"),
                "cluster": cluster,
                "cost": cost.basis,
            },
            fix_guidance=guidance,
        )
