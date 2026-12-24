"""AWS-13 - Route 53 record pointing to a resource that no longer exists.

Default severity high: whoever creates the missing resource (a bucket with
the same name, an Elastic Beanstalk environment with the same prefix, or an
Elastic IP that lands on the same address) serves content under your domain:
phishing, cookie theft, a trusted look for malware.

Only public hosted zones. Three kinds of target, each confirmed before being
reported, to keep the noise down:
- S3 website endpoint (CNAME or alias): the bucket is not in this account and
  an anonymous request to S3 answers ``NoSuchBucket`` (nobody owns the name);
- Elastic Beanstalk CNAME: no environment of this account has it and the
  name no longer resolves;
- A record on an address AWS publishes as EC2, in a region this scan covers,
  that no Elastic IP or network interface of the account holds.

Passive only: DNS lookups, the public AWS IP ranges file and anonymous HEAD
requests to S3. Nothing is created or claimed. DNS records are not billed.
"""

import asyncio
import ipaddress
import json
import re
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx
from botocore import UNSIGNED
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.checks.aws.client import AWS_CONFIG, GLOBAL_REGION, AwsCaller, error_code
from app.checks.aws.common import AwsCheck
from app.checks.aws.helpers import q
from app.checks.aws.pricing import CostEstimate
from app.checks.engine.base import (
    CheckContext,
    CheckFailedError,
    ControlSpec,
    FindingDraft,
    ResourceRef,
)
from app.domain.enums import ActionType, DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

IP_RANGES_URL = "https://ip-ranges.amazonaws.com/ip-ranges.json"
S3_WEBSITE_CNAME = re.compile(
    r"^(?P<bucket>.+)\.s3-website[.-](?P<region>[a-z]{2}(-gov)?-[a-z]+-\d)\.amazonaws\.com\.?$"
)
S3_WEBSITE_ALIAS = re.compile(
    r"^s3-website[.-](?P<region>[a-z]{2}(-gov)?-[a-z]+-\d)\.amazonaws\.com\.?$"
)
BEANSTALK_CNAME = re.compile(
    r"^(?P<prefix>[^.]+)(\.(?P<region>[a-z]{2}(-gov)?-[a-z]+-\d))?\.elasticbeanstalk\.com\.?$"
)

IpRangesFetcher = Callable[[], Awaitable[dict[str, Any]]]
Resolver = Callable[[str], Awaitable[bool]]


async def fetch_ip_ranges() -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(IP_RANGES_URL)
        response.raise_for_status()
        data: dict[str, Any] = json.loads(response.text)
        return data


async def resolves(hostname: str) -> bool:
    """True when the name resolves to at least one address."""
    loop = asyncio.get_running_loop()
    try:
        return bool(await loop.getaddrinfo(hostname.rstrip("."), None))
    except socket.gaierror:
        return False


@dataclass(frozen=True)
class Dangling:
    kind: str
    target: str
    reason: str


def _ec2_networks(ranges: dict[str, Any], regions: set[str]) -> list[ipaddress.IPv4Network]:
    return [
        ipaddress.ip_network(p["ip_prefix"])  # type: ignore[misc]
        for p in ranges.get("prefixes", [])
        if p.get("service") == "EC2" and p.get("region") in regions
    ]


class DanglingDnsRecord(AwsCheck):
    spec = ControlSpec(
        id="AWS-13",
        provider="aws",
        title_en="DNS record pointing to a deleted resource",
        title_fr="Enregistrement DNS pointant vers une ressource disparue",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.PUBLIC_EXPOSURE,
        default_severity=Severity.HIGH,
    )
    required_actions = (
        "route53:ListHostedZones",
        "route53:ListResourceRecordSets",
        "s3:ListAllMyBuckets",
        "elasticbeanstalk:DescribeEnvironments",
        "ec2:DescribeAddresses",
        "ec2:DescribeNetworkInterfaces",
    )

    def __init__(
        self,
        ip_ranges: IpRangesFetcher = fetch_ip_ranges,
        resolver: Resolver = resolves,
    ) -> None:
        self._ip_ranges = ip_ranges
        self._resolves = resolver

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        session = self.session(context)
        aws = self.caller()

        async with session.client("route53", region_name=GLOBAL_REGION, config=AWS_CONFIG) as r53:
            zones = [
                z
                async for z in aws.paginate(r53, "list_hosted_zones", "HostedZones")
                if not z.get("Config", {}).get("PrivateZone")
            ]
            records: list[tuple[dict[str, Any], dict[str, Any]]] = []
            for zone in zones:
                async for record in aws.paginate(
                    r53, "list_resource_record_sets", "ResourceRecordSets", HostedZoneId=zone["Id"]
                ):
                    records.append((zone, record))
        if not records:
            return []

        lookup = _Lookup(self, context, aws, session)
        drafts: list[FindingDraft] = []
        for zone, record in records:
            dangling = await lookup.check(record)
            if dangling is not None:
                drafts.append(_draft(zone, record, dangling))
        return drafts


class _Lookup:
    """Lazily loads what the account owns, only for the kinds of target seen."""

    def __init__(
        self, control: DanglingDnsRecord, context: CheckContext, aws: AwsCaller, session: Any
    ):
        self.control = control
        self.context = context
        self.aws = aws
        self.session = session
        self._buckets: set[str] | None = None
        self._beanstalk: dict[str, set[str]] = {}
        self._owned_ips: set[str] | None = None
        self._ec2_networks: list[ipaddress.IPv4Network] | None = None

    async def check(self, record: dict[str, Any]) -> Dangling | None:
        record_type = record.get("Type")
        alias = record.get("AliasTarget")
        if alias:
            match = S3_WEBSITE_ALIAS.match(str(alias.get("DNSName", "")).lower())
            if match:
                bucket = str(record["Name"]).rstrip(".").lower()
                return await self._s3(bucket, str(alias["DNSName"]))
            return None
        values = [str(v.get("Value", "")) for v in record.get("ResourceRecords", [])]
        if record_type == "CNAME":
            for value in values:
                target = value.lower()
                s3 = S3_WEBSITE_CNAME.match(target)
                if s3:
                    return await self._s3(s3.group("bucket"), value)
                eb = BEANSTALK_CNAME.match(target)
                if eb:
                    return await self._beanstalk_target(eb.group("region") or "us-east-1", value)
        if record_type == "A":
            for value in values:
                found = await self._ip(value)
                if found:
                    return found
        return None

    async def _s3(self, bucket: str, target: str) -> Dangling | None:
        if self._buckets is None:
            async with self.session.client(
                "s3", region_name=GLOBAL_REGION, config=AWS_CONFIG
            ) as s3:
                listing = await self.aws.require(s3, "list_buckets")
            self._buckets = {b["Name"].lower() for b in listing.get("Buckets", [])}
        if bucket in self._buckets:
            return None
        # Anonymous request: 404 means no one in the world owns the name.
        anonymous = AWS_CONFIG.merge(Config(signature_version=UNSIGNED))
        try:
            async with self.session.client("s3", region_name=GLOBAL_REGION, config=anonymous) as s3:
                await s3.head_bucket(Bucket=bucket)
        except ClientError as exc:
            code = error_code(exc)
            if code in ("404", "NoSuchBucket"):
                return Dangling("s3_website", target, f"bucket {bucket} does not exist")
            if code in ("403", "301", "400", "AccessDenied"):
                return None  # the bucket exists, owned by someone (maybe another of your accounts)
            raise CheckFailedError(self.control.spec.id, code, "head_bucket") from exc
        except BotoCoreError as exc:
            raise CheckFailedError(self.control.spec.id, type(exc).__name__, "head_bucket") from exc
        return None

    async def _beanstalk_target(self, region: str, target: str) -> Dangling | None:
        if region not in self._beanstalk:
            async with self.session.client(
                "elasticbeanstalk", region_name=region, config=AWS_CONFIG
            ) as eb:
                environments = await self.aws.collect(
                    eb, "describe_environments", "Environments", IncludeDeleted=False
                )
            self._beanstalk[region] = {
                str(e.get("CNAME", "")).lower().rstrip(".") for e in environments if e.get("CNAME")
            }
        if target.lower().rstrip(".") in self._beanstalk[region]:
            return None
        if await self.control._resolves(target):
            return None  # still answers: an environment of another account holds it
        return Dangling(
            "elastic_beanstalk", target, "no environment has this name and it no longer resolves"
        )

    async def _ip(self, value: str) -> Dangling | None:
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            return None
        if address.version != 4 or not address.is_global:
            return None
        if self._ec2_networks is None:
            try:
                ranges = await self.control._ip_ranges()
            except Exception as exc:  # noqa: BLE001 - surfaced as a control failure
                raise CheckFailedError(
                    self.control.spec.id, "IpRangesUnavailable", type(exc).__name__
                ) from exc
            self._ec2_networks = _ec2_networks(ranges, set(self.context.regions))
        if not any(address in network for network in self._ec2_networks):
            return None  # not an AWS address of a region this scan covers
        if self._owned_ips is None:
            self._owned_ips = await self._load_owned_ips()
        if value in self._owned_ips:
            return None
        return Dangling(
            "ec2_ip", value, "AWS EC2 address held by no Elastic IP or interface of this account"
        )

    async def _load_owned_ips(self) -> set[str]:
        owned: set[str] = set()
        for region in self.context.regions:
            async with self.session.client("ec2", region_name=region, config=AWS_CONFIG) as ec2:
                addresses = await self.aws.require(ec2, "describe_addresses")
                owned.update(
                    a["PublicIp"] for a in addresses.get("Addresses", []) if a.get("PublicIp")
                )
                async for eni in self.aws.paginate(
                    ec2, "describe_network_interfaces", "NetworkInterfaces"
                ):
                    public_ip = (eni.get("Association") or {}).get("PublicIp")
                    if public_ip:
                        owned.add(public_ip)
        return owned


def _draft(zone: dict[str, Any], record: dict[str, Any], dangling: Dangling) -> FindingDraft:
    zone_id = str(zone["Id"]).split("/")[-1]
    name = str(record["Name"])
    record_type = str(record["Type"])
    identifier = record.get("SetIdentifier")
    resource_id = f"{zone_id}/{name}/{record_type}" + (f"/{identifier}" if identifier else "")
    cost = CostEstimate.free("DNS records are not billed one by one")
    change_batch = json.dumps(
        {"Changes": [{"Action": "DELETE", "ResourceRecordSet": record}]}, separators=(",", ":")
    )
    return FindingDraft(
        resource=ResourceRef(
            resource_id=resource_id,
            resource_type="route53_record",
            region=None,
            name=name.rstrip("."),
        ),
        monthly_cost=cost.money,
        monthly_saving=Money.zero(cost.money.currency),
        evidence={
            "hosted_zone_id": zone_id,
            "hosted_zone": zone.get("Name"),
            "record_name": name,
            "record_type": record_type,
            "target_kind": dangling.kind,
            "target": dangling.target,
            "reason": dangling.reason,
            "record": record,
            "cost": cost.basis,
        },
        fix_guidance=FixGuidance(
            summary_en=(
                f"Delete the DNS record {name.rstrip('.')} ({record_type}) that points to "
                f"{dangling.target}."
            ),
            summary_fr=(
                f"Supprimer l'enregistrement DNS {name.rstrip('.')} ({record_type}) qui pointe "
                f"vers {dangling.target}."
            ),
            why_en=(
                "The target no longer exists. Whoever recreates it serves content under your "
                "domain: phishing, cookie theft, malware with your name on it."
            ),
            why_fr=(
                "La cible n'existe plus. Quiconque la recrée sert du contenu sous votre domaine : "
                "hameçonnage, vol de cookies, logiciels malveillants à votre nom."
            ),
            cli=(
                f"aws route53 change-resource-record-sets --hosted-zone-id {q(zone_id)} "
                f"--change-batch {q(change_batch)}"
            ),
            downtime_risk=DowntimeRisk.NONE,
            reversible=False,
            prerequisites=[
                "Keep a copy of the record (in the evidence) in case it must be recreated.",
                "If the name is still needed, recreate the target resource in your account "
                "first, then keep the record.",
            ],
            docs_url="https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/resource-record-sets-deleting.html",
        ),
    )
