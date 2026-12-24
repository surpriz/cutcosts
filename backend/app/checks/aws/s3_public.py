"""AWS-01 - Public S3 bucket.

Default severity critical: anyone on the Internet can read (sometimes list or
write) the bucket, which is the most common source of data leaks on AWS.
Lowered to high when the bucket hosts a static website, where public read
is often on purpose but still worth a look.

A bucket counts as public only when AWS would actually let the public in:
its policy is public (AWS' own ``GetBucketPolicyStatus``) and no
``RestrictPublicBuckets`` block applies, or its ACL grants AllUsers /
AuthenticatedUsers and no ``IgnorePublicAcls`` block applies (bucket or
account level).
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from app.checks.aws.client import AWS_CONFIG, GLOBAL_REGION, AwsCaller
from app.checks.aws.common import AwsCheck, tags_dict
from app.checks.aws.helpers import q
from app.checks.aws.pricing import Component, CostEstimate, combine
from app.checks.engine.base import CheckContext, ControlSpec, FindingDraft, ResourceRef
from app.domain.enums import ActionType, DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance, IacSnippets
from app.domain.money import Money

PUBLIC_GRANTEES = {
    "http://acs.amazonaws.com/groups/global/AllUsers": "AllUsers",
    "http://acs.amazonaws.com/groups/global/AuthenticatedUsers": "AuthenticatedUsers",
}
GIB = Decimal(1024**3)


def bucket_region(location: dict[str, Any] | None) -> str:
    """``GetBucketLocation`` answers None for us-east-1 and "EU" for eu-west-1."""
    constraint = (location or {}).get("LocationConstraint")
    if not constraint:
        return "us-east-1"
    if constraint == "EU":
        return "eu-west-1"
    return str(constraint)


def _block(config: dict[str, Any] | None, flag: str) -> bool:
    if not config:
        return False
    return bool(config.get("PublicAccessBlockConfiguration", {}).get(flag))


class PublicS3Bucket(AwsCheck):
    spec = ControlSpec(
        id="AWS-01",
        provider="aws",
        title_en="Public S3 bucket",
        title_fr="Bucket S3 public",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.PUBLIC_EXPOSURE,
        default_severity=Severity.CRITICAL,
    )
    required_actions = (
        "s3:GetAccountPublicAccessBlock",
        "s3:ListAllMyBuckets",
        "s3:GetBucketLocation",
        "s3:GetBucketPublicAccessBlock",
        "s3:GetBucketPolicyStatus",
        "s3:GetBucketAcl",
        "s3:GetBucketWebsite",
        "s3:GetBucketTagging",
        "cloudwatch:GetMetricStatistics",
        "pricing:GetProducts",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        session = self.session(context)
        aws = self.caller()

        async with session.client("s3control", region_name=GLOBAL_REGION, config=AWS_CONFIG) as s3c:
            account_block = await aws.call(
                s3c,
                "get_public_access_block",
                AccountId=context.account_identifier,
                absent=("NoSuchPublicAccessBlockConfiguration",),
            )
        if _block(account_block, "RestrictPublicBuckets") and _block(
            account_block, "IgnorePublicAcls"
        ):
            # Account-wide block: no bucket of this account can be public.
            return []

        async with session.client("s3", region_name=GLOBAL_REGION, config=AWS_CONFIG) as s3:
            listing = await aws.require(s3, "list_buckets")
            buckets = [b["Name"] for b in listing.get("Buckets", [])]
            located = [
                (name, bucket_region(await aws.require(s3, "get_bucket_location", Bucket=name)))
                for name in buckets
            ]

        drafts: list[FindingDraft] = []
        for name, region in located:
            draft = await self._inspect(context, aws, session, name, region, account_block)
            if draft is not None:
                drafts.append(draft)
        return drafts

    async def _inspect(
        self,
        context: CheckContext,
        aws: AwsCaller,
        session: Any,
        name: str,
        region: str,
        account_block: dict[str, Any] | None,
    ) -> FindingDraft | None:
        async with session.client("s3", region_name=region, config=AWS_CONFIG) as s3:
            bucket_block = await aws.call(
                s3,
                "get_public_access_block",
                Bucket=name,
                absent=("NoSuchPublicAccessBlockConfiguration",),
            )
            restrict = _block(bucket_block, "RestrictPublicBuckets") or _block(
                account_block, "RestrictPublicBuckets"
            )
            ignore_acls = _block(bucket_block, "IgnorePublicAcls") or _block(
                account_block, "IgnorePublicAcls"
            )

            policy_public = False
            if not restrict:
                status = await aws.call(
                    s3, "get_bucket_policy_status", Bucket=name, absent=("NoSuchBucketPolicy",)
                )
                policy_public = bool((status or {}).get("PolicyStatus", {}).get("IsPublic"))

            acl_grants: list[dict[str, str]] = []
            if not ignore_acls:
                acl = await aws.require(s3, "get_bucket_acl", Bucket=name)
                for grant in acl.get("Grants", []):
                    group = PUBLIC_GRANTEES.get(grant.get("Grantee", {}).get("URI", ""))
                    if group:
                        acl_grants.append(
                            {"grantee": group, "permission": grant.get("Permission", "")}
                        )

            if not policy_public and not acl_grants:
                return None

            website = await aws.call(
                s3, "get_bucket_website", Bucket=name, absent=("NoSuchWebsiteConfiguration",)
            )
            tagging = await aws.call(
                s3, "get_bucket_tagging", Bucket=name, absent=("NoSuchTagSet",)
            )

        tags = tags_dict((tagging or {}).get("TagSet"))
        cost = await self._cost(context, session, name, region)
        is_website = website is not None
        return FindingDraft(
            resource=ResourceRef(
                resource_id=f"arn:aws:s3:::{name}",
                resource_type="s3_bucket",
                region=region,
                name=name,
                tags=tags or None,
            ),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            severity=Severity.HIGH if is_website else None,
            evidence={
                "bucket": name,
                "region": region,
                "public_via_policy": policy_public,
                "public_acl_grants": acl_grants,
                "bucket_public_access_block": (bucket_block or {}).get(
                    "PublicAccessBlockConfiguration"
                ),
                "account_public_access_block": (account_block or {}).get(
                    "PublicAccessBlockConfiguration"
                ),
                "static_website_hosting": is_website,
                "cost": cost.basis,
                "checked_at": datetime.now(UTC).isoformat(timespec="seconds"),
            },
            fix_guidance=_guidance(name, region, is_website),
        )

    async def _cost(
        self, context: CheckContext, session: Any, name: str, region: str
    ) -> CostEstimate:
        """Standard storage of the bucket, from its daily CloudWatch size metric."""
        size_gib: Decimal | None = None
        reason: str | None = None
        now = datetime.now(UTC)
        try:
            async with session.client("cloudwatch", region_name=region, config=AWS_CONFIG) as cw:
                stats = await cw.get_metric_statistics(
                    Namespace="AWS/S3",
                    MetricName="BucketSizeBytes",
                    Dimensions=[
                        {"Name": "BucketName", "Value": name},
                        {"Name": "StorageType", "Value": "StandardStorage"},
                    ],
                    StartTime=now - timedelta(days=3),
                    EndTime=now,
                    Period=86400,
                    Statistics=["Average"],
                )
            points = sorted(stats.get("Datapoints", []), key=lambda p: p["Timestamp"])
            if points:
                size_gib = (Decimal(str(points[-1]["Average"])) / GIB).quantize(Decimal("0.001"))
            else:
                reason = "no size metric yet (empty bucket or created less than 2 days ago)"
        except Exception as exc:  # noqa: BLE001 - cost is best effort, the risk is not
            reason = f"size metric unavailable ({type(exc).__name__})"

        unit_price, price_reason = await self.prices(context).s3_standard_gb_month(region)
        return combine(
            [
                Component(
                    "S3 Standard storage",
                    size_gib,
                    "GB-month",
                    unit_price,
                    missing_reason=reason or price_reason,
                )
            ],
            note="Standard storage class only; requests and transfer not included",
        )


def _guidance(name: str, region: str, is_website: bool) -> FixGuidance:
    prerequisites = [
        "Check who reads this bucket from the Internet (applications, partners, CDN) "
        "before blocking public access.",
        "If a CloudFront distribution serves it, switch it to Origin Access Control first.",
    ]
    if is_website:
        prerequisites.append(
            "This bucket hosts a static website: serve it through CloudFront with "
            "Origin Access Control, then block public access."
        )
    return FixGuidance(
        summary_en=f"Block public access on the S3 bucket {name} ({region}).",
        summary_fr=f"Bloquer l'accès public au bucket S3 {name} ({region}).",
        why_en=(
            "Anyone on the Internet can reach this bucket through its policy or ACL. "
            "Public buckets are the most common cause of data leaks on AWS."
        ),
        why_fr=(
            "N'importe qui sur Internet peut atteindre ce bucket via sa politique ou son ACL. "
            "Les buckets publics sont la première cause de fuite de données sur AWS."
        ),
        cli=(
            f"aws s3api put-public-access-block --bucket {q(name)} --region {q(region)} "
            "--public-access-block-configuration "
            "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true"
        ),
        iac=IacSnippets(
            terraform=(
                f'resource "aws_s3_bucket_public_access_block" "{_tf_name(name)}" {{\n'
                f'  bucket                  = "{name}"\n'
                "  block_public_acls       = true\n"
                "  ignore_public_acls      = true\n"
                "  block_public_policy     = true\n"
                "  restrict_public_buckets = true\n"
                "}"
            ),
            cloudformation=(
                "PublicAccessBlockConfiguration:\n"
                "  BlockPublicAcls: true\n"
                "  IgnorePublicAcls: true\n"
                "  BlockPublicPolicy: true\n"
                "  RestrictPublicBuckets: true"
            ),
        ),
        downtime_risk=DowntimeRisk.MEDIUM,
        reversible=True,
        prerequisites=prerequisites,
        docs_url="https://docs.aws.amazon.com/AmazonS3/latest/userguide/access-control-block-public-access.html",
    )


def _tf_name(name: str) -> str:
    return "".join(c if c.isalnum() else "_" for c in name)
