"""Logging and detection: AWS-09, AWS-10. Both are account-level.

Default severity of each control:
- AWS-09 high: without a trail, nobody can tell after an incident who did
  what, and an intrusion or a crypto-mining spree goes unexplained.
- AWS-10 medium: GuardDuty is the cheapest way to spot crypto-mining and
  stolen credentials, but its absence is not an opening by itself.
"""

from typing import Any

from app.checks.aws.client import AWS_CONFIG, require_regions
from app.checks.aws.common import AwsCheck
from app.checks.aws.helpers import q, zero
from app.checks.engine.base import (
    CheckContext,
    ControlSpec,
    FindingDraft,
    account_resource,
)
from app.domain.enums import ActionType, DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance


def captures_all_management_events(selectors: dict[str, Any]) -> bool:
    """True when the trail records every management event, reads and writes.

    Handles basic event selectors and advanced ones. An advanced selector with
    a ``readOnly`` condition keeps only reads or only writes: not enough.
    """
    for selector in selectors.get("EventSelectors") or []:
        if selector.get("IncludeManagementEvents") is True and (
            selector.get("ReadWriteType", "All") == "All"
        ):
            return True
    for selector in selectors.get("AdvancedEventSelectors") or []:
        fields = selector.get("FieldSelectors") or []
        management = any(
            f.get("Field") == "eventCategory" and "Management" in (f.get("Equals") or [])
            for f in fields
        )
        restricted = any(f.get("Field") == "readOnly" for f in fields)
        if management and not restricted:
            return True
    return False


class CloudTrailDisabledCheck(AwsCheck):
    spec = ControlSpec(
        id="AWS-09",
        provider="aws",
        title_en="CloudTrail disabled",
        title_fr="CloudTrail désactivé",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.LOGGING,
        default_severity=Severity.HIGH,
    )
    required_actions = (
        "cloudtrail:DescribeTrails",
        "cloudtrail:GetTrailStatus",
        "cloudtrail:GetEventSelectors",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        region = require_regions(self.spec.id, context.regions)[0]
        aws = self.caller()
        session = self.session(context)
        trails: list[dict[str, Any]] = []
        async with session.client("cloudtrail", region_name=region, config=AWS_CONFIG) as ct:
            # Shadow trails make multi-region and organization trails visible
            # from any region; GetTrailStatus needs their ARN.
            response = await aws.require(ct, "describe_trails", includeShadowTrails=True)
            for trail in response.get("trailList", []):
                status = await aws.require(ct, "get_trail_status", Name=trail["TrailARN"])
                entry: dict[str, Any] = {
                    "name": trail.get("Name"),
                    "home_region": trail.get("HomeRegion"),
                    "multi_region": bool(trail.get("IsMultiRegionTrail")),
                    "organization_trail": bool(trail.get("IsOrganizationTrail")),
                    "logging": bool(status.get("IsLogging")),
                    "all_management_events": None,
                }
                if entry["multi_region"] and entry["logging"]:
                    # A trail can log while dropping management events (data
                    # events only) or keeping only reads or only writes.
                    selectors = await aws.require(
                        ct, "get_event_selectors", TrailName=trail["TrailARN"]
                    )
                    entry["all_management_events"] = captures_all_management_events(selectors)
                trails.append(entry)

        if any(t["all_management_events"] for t in trails):
            return []

        if not trails:
            reason = "no_trail"
        elif any(t["multi_region"] and t["logging"] for t in trails):
            reason = "management_events_not_logged"
        else:
            reason = "no_multi_region_trail_logging"
        trail_name = "cutcosts-recommended-trail"
        bucket = f"<your-cloudtrail-bucket-{context.account_identifier}>"
        guidance = FixGuidance(
            summary_en=(
                f"Turn on a multi-region CloudTrail trail in account "
                f"{context.account_identifier}."
            ),
            summary_fr=(
                f"Activer un trail CloudTrail multi-régions sur le compte "
                f"{context.account_identifier}."
            ),
            why_en=(
                "CloudTrail records who did what in the account. Without it, an intrusion, a "
                "leaked key or a sudden bill spike cannot be investigated. The first copy of "
                "management events is free; you only pay for the S3 storage."
            ),
            why_fr=(
                "CloudTrail enregistre qui a fait quoi dans le compte. Sans lui, impossible "
                "d'enquêter sur une intrusion, une clé fuitée ou une facture qui explose. La "
                "première copie des événements de gestion est gratuite ; seul le stockage S3 "
                "est payant."
            ),
            cli=(
                f"aws cloudtrail create-trail --name {trail_name} --s3-bucket-name {bucket} "
                f"--is-multi-region-trail --enable-log-file-validation --region {q(region)}\n"
                f"aws cloudtrail start-logging --name {trail_name} --region {q(region)}"
            ),
            downtime_risk=DowntimeRisk.NONE,
            reversible=True,
            prerequisites=[
                "An S3 bucket with the bucket policy CloudTrail requires (the console "
                "creates both in one step)."
            ],
            docs_url="https://docs.aws.amazon.com/awscloudtrail/latest/userguide/cloudtrail-create-a-trail-using-the-console-first-time.html",
        )
        return [
            FindingDraft(
                resource=account_resource(context),
                monthly_cost=zero(context),
                monthly_saving=zero(context),
                evidence={"reason": reason, "queried_region": region, "trails": trails},
                fix_guidance=guidance,
            )
        ]


class GuardDutyDisabledCheck(AwsCheck):
    spec = ControlSpec(
        id="AWS-10",
        provider="aws",
        title_en="GuardDuty disabled",
        title_fr="GuardDuty désactivé",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.LOGGING,
        default_severity=Severity.MEDIUM,
    )
    required_actions = ("guardduty:ListDetectors", "guardduty:GetDetector")

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        regions = require_regions(self.spec.id, context.regions)
        aws = self.caller()
        session = self.session(context)
        missing: list[str] = []
        suspended: dict[str, str] = {}
        for region in regions:
            async with session.client("guardduty", region_name=region, config=AWS_CONFIG) as gd:
                detector_ids = [
                    str(d) for d in await aws.collect(gd, "list_detectors", "DetectorIds")
                ]
                enabled = False
                for detector_id in detector_ids:
                    detector = await aws.require(gd, "get_detector", DetectorId=detector_id)
                    if detector.get("Status") == "ENABLED":
                        enabled = True
                        break
                    suspended[region] = detector_id
                if enabled:
                    suspended.pop(region, None)
                elif region not in suspended:
                    missing.append(region)

        if not missing and not suspended:
            return []

        commands = [
            f"aws guardduty create-detector --enable --region {q(region)}" for region in missing
        ] + [
            f"aws guardduty update-detector --detector-id {q(detector_id)} --enable "
            f"--region {q(region)}"
            for region, detector_id in sorted(suspended.items())
        ]
        off = sorted(missing + list(suspended))
        guidance = FixGuidance(
            summary_en=f"Enable GuardDuty in {len(off)} region(s): {', '.join(off)}.",
            summary_fr=f"Activer GuardDuty dans {len(off)} région(s) : {', '.join(off)}.",
            why_en=(
                "GuardDuty spots crypto-mining, stolen credentials and calls from known "
                "malicious addresses. It is billed on volume (typically a few dollars a month "
                "for a small account) with a 30-day free trial per region."
            ),
            why_fr=(
                "GuardDuty repère le minage de cryptomonnaie, les identifiants volés et les "
                "appels depuis des adresses malveillantes connues. Il est facturé au volume "
                "(souvent quelques dollars par mois pour un petit compte), avec 30 jours "
                "d'essai gratuit par région."
            ),
            cli="\n".join(commands),
            downtime_risk=DowntimeRisk.NONE,
            reversible=True,
            docs_url="https://docs.aws.amazon.com/guardduty/latest/ug/guardduty_settingup.html",
        )
        return [
            FindingDraft(
                resource=account_resource(context),
                monthly_cost=zero(context),
                monthly_saving=zero(context),
                evidence={
                    "regions_checked": list(regions),
                    "regions_without_detector": missing,
                    "regions_suspended": sorted(suspended),
                },
                fix_guidance=guidance,
            )
        ]
