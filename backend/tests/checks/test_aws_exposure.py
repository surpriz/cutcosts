"""AWS-01 to AWS-05 and AWS-13: one positive and one negative case each,
plus the edge cases that decide severity, cost and failure."""

import json
import shlex
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.checks.aws.dangling_dns import DanglingDnsRecord
from app.checks.aws.rds_public import PublicRdsInstance
from app.checks.aws.s3_public import PublicS3Bucket, bucket_region
from app.checks.aws.security_groups import OpenDatabasePort, OpenRemoteAdmin, open_rules
from app.checks.aws.snapshots_public import PublicSnapshot
from app.checks.engine import FindingDraft
from app.checks.engine.base import CheckFailedError
from app.domain.enums import Severity
from tests.checks.aws_fakes import FakeAws, client_error, context, price_list

REGION = "eu-west-3"
ALL_USERS = "http://acs.amazonaws.com/groups/global/AllUsers"


def _assert_complete(draft: FindingDraft) -> None:
    """What every finding of these controls must carry (master plan 8.4)."""
    assert draft.evidence
    assert "cost" in draft.evidence
    assert draft.monthly_saving.amount == 0  # pure risk: explicit zero
    assert draft.monthly_saving.currency == draft.monthly_cost.currency
    guidance = draft.fix_guidance
    assert guidance.summary_en and guidance.summary_fr and guidance.why_en and guidance.why_fr
    assert guidance.cli


# --------------------------------------------------------------------- AWS-01


def s3_account(
    *,
    account_block: Any = None,
    policy_public: bool = False,
    acl_public: bool = False,
    website: bool = False,
    bucket_block: Any = None,
    size_bytes: float | None = 5 * 1024**3,
) -> FakeAws:
    aws = FakeAws()
    aws.on(
        "s3control",
        "get_public_access_block",
        account_block or client_error("NoSuchPublicAccessBlockConfiguration"),
    )
    aws.on("s3", "list_buckets", {"Buckets": [{"Name": "acme-data"}]})
    aws.on("s3", "get_bucket_location", {"LocationConstraint": REGION})
    aws.on(
        "s3",
        "get_public_access_block",
        bucket_block or client_error("NoSuchPublicAccessBlockConfiguration"),
    )
    aws.on(
        "s3",
        "get_bucket_policy_status",
        (
            {"PolicyStatus": {"IsPublic": True}}
            if policy_public
            else client_error("NoSuchBucketPolicy")
        ),
    )
    grants = [{"Grantee": {"URI": ALL_USERS}, "Permission": "READ"}] if acl_public else []
    aws.on("s3", "get_bucket_acl", {"Grants": grants})
    aws.on(
        "s3",
        "get_bucket_website",
        (
            {"IndexDocument": {"Suffix": "index.html"}}
            if website
            else client_error("NoSuchWebsiteConfiguration")
        ),
    )
    aws.on("s3", "get_bucket_tagging", {"TagSet": [{"Key": "env", "Value": "production"}]})
    points = [] if size_bytes is None else [{"Timestamp": datetime.now(UTC), "Average": size_bytes}]
    aws.on("cloudwatch", "get_metric_statistics", {"Datapoints": points})
    aws.on("pricing", "get_products", price_list(("0.024", {}), begin_range="0"))
    return aws


class TestPublicS3Bucket:
    async def test_public_policy_is_reported_with_cost_and_fix(self) -> None:
        aws = s3_account(policy_public=True)

        [draft] = await PublicS3Bucket().run(context(aws))

        _assert_complete(draft)
        assert draft.resource.resource_id == "arn:aws:s3:::acme-data"
        assert draft.resource.region == REGION
        assert draft.severity is None  # control default: critical
        assert draft.evidence["public_via_policy"] is True
        assert draft.monthly_cost.amount == Decimal("0.12")  # 5 GiB x 0.024
        assert draft.evidence["cost"]["status"] == "estimated"
        assert "--bucket acme-data --region eu-west-3" in draft.fix_guidance.cli
        assert draft.resource.tags == {"env": "production"}

    async def test_private_bucket_is_clean(self) -> None:
        assert await PublicS3Bucket().run(context(s3_account())) == []

    async def test_public_policy_neutralised_by_account_block(self) -> None:
        block = {
            "PublicAccessBlockConfiguration": {
                "RestrictPublicBuckets": True,
                "IgnorePublicAcls": True,
            }
        }
        aws = s3_account(policy_public=True, acl_public=True, account_block=block)

        assert await PublicS3Bucket().run(context(aws)) == []
        assert aws.count("list_buckets") == 0  # nothing can be public, nothing listed

    async def test_public_acl_is_reported(self) -> None:
        [draft] = await PublicS3Bucket().run(context(s3_account(acl_public=True)))
        assert draft.evidence["public_acl_grants"] == [
            {"grantee": "AllUsers", "permission": "READ"}
        ]

    async def test_acl_ignored_by_bucket_block_is_clean(self) -> None:
        block = {"PublicAccessBlockConfiguration": {"IgnorePublicAcls": True}}
        aws = s3_account(acl_public=True, bucket_block=block)
        assert await PublicS3Bucket().run(context(aws)) == []

    async def test_static_website_is_lowered_to_high(self) -> None:
        [draft] = await PublicS3Bucket().run(context(s3_account(policy_public=True, website=True)))
        assert draft.severity is Severity.HIGH

    async def test_missing_size_metric_gives_unavailable_cost_not_a_guess(self) -> None:
        [draft] = await PublicS3Bucket().run(
            context(s3_account(policy_public=True, size_bytes=None))
        )
        assert draft.monthly_cost.amount == 0
        assert draft.evidence["cost"]["status"] == "unavailable"

    async def test_access_denied_fails_the_control(self) -> None:
        aws = s3_account(policy_public=True)
        aws.on("s3", "get_bucket_acl", client_error("AccessDenied"))
        with pytest.raises(CheckFailedError) as raised:
            await PublicS3Bucket().run(context(aws))
        assert raised.value.code == "AccessDenied"
        assert raised.value.control_id == "AWS-01"

    def test_bucket_region_quirks(self) -> None:
        assert bucket_region({"LocationConstraint": None}) == "us-east-1"
        assert bucket_region({"LocationConstraint": "EU"}) == "eu-west-1"
        assert bucket_region({"LocationConstraint": "eu-west-3"}) == "eu-west-3"


# --------------------------------------------------------------------- AWS-02


def snapshot_account(
    *,
    ebs_public: bool = False,
    rds_restore: list[str] | None = None,
    cluster_restore: list[str] | None = None,
) -> FakeAws:
    aws = FakeAws()
    ebs = [{"SnapshotId": "snap-0abc", "VolumeSize": 100, "VolumeId": "vol-1", "Encrypted": False}]
    aws.on("ec2", "describe_snapshots", {"Snapshots": ebs if ebs_public else []})
    aws.on(
        "rds",
        "describe_db_snapshots",
        {
            "DBSnapshots": [
                {"DBSnapshotIdentifier": "db-snap", "AllocatedStorage": 20, "Engine": "postgres"}
            ]
        },
    )
    aws.on(
        "rds",
        "describe_db_snapshot_attributes",
        {
            "DBSnapshotAttributesResult": {
                "DBSnapshotAttributes": [
                    {"AttributeName": "restore", "AttributeValues": rds_restore or []}
                ]
            }
        },
    )
    aws.on(
        "rds",
        "describe_db_cluster_snapshots",
        {"DBClusterSnapshots": [{"DBClusterSnapshotIdentifier": "cluster-snap"}]},
    )
    aws.on(
        "rds",
        "describe_db_cluster_snapshot_attributes",
        {
            "DBClusterSnapshotAttributesResult": {
                "DBClusterSnapshotAttributes": [
                    {"AttributeName": "restore", "AttributeValues": cluster_restore or []}
                ]
            }
        },
    )
    aws.on(
        "pricing",
        "get_products",
        lambda **p: (
            price_list(
                ("0.05", {"usagetype": "EUW3-EBS:SnapshotUsage"}),
                ("0.0125", {"usagetype": "EUW3-EBS:SnapshotArchiveStorage"}),
            )
            if p["ServiceCode"] == "AmazonEC2"
            else price_list(("0.095", {"usagetype": "EUW3-RDS:ChargedBackupUsage"}))
        ),
    )
    return aws


class TestPublicSnapshot:
    async def test_public_ebs_snapshot(self) -> None:
        aws = snapshot_account(ebs_public=True)

        [draft] = await PublicSnapshot().run(context(aws))

        _assert_complete(draft)
        assert draft.resource.resource_id == "snap-0abc"
        assert draft.monthly_cost.amount == Decimal("5.00")  # 100 GB x 0.05, archive tier ignored
        assert "--group-names all --region eu-west-3" in draft.fix_guidance.cli
        call = next(c for c in aws.calls if c[2] == "describe_snapshots")
        assert call[3] == {"OwnerIds": ["self"], "RestorableByUserIds": ["all"]}

    async def test_public_rds_and_cluster_snapshots(self) -> None:
        aws = snapshot_account(rds_restore=["all"], cluster_restore=["all", "210987654321"])

        drafts = await PublicSnapshot().run(context(aws))

        kinds = {d.resource.resource_type: d for d in drafts}
        assert set(kinds) == {"rds_snapshot", "rds_cluster_snapshot"}
        assert kinds["rds_snapshot"].monthly_cost.amount == Decimal("1.90")
        assert kinds["rds_cluster_snapshot"].evidence["cost"]["status"] == "unavailable"
        assert "--values-to-remove all" in kinds["rds_cluster_snapshot"].fix_guidance.cli
        for draft in drafts:
            _assert_complete(draft)

    async def test_private_or_shared_with_one_account_is_clean(self) -> None:
        aws = snapshot_account(rds_restore=["210987654321"])
        assert await PublicSnapshot().run(context(aws)) == []

    async def test_every_region_is_inspected(self) -> None:
        aws = snapshot_account()
        await PublicSnapshot().run(context(aws, regions=("eu-west-3", "us-east-1")))
        regions = {c[1] for c in aws.calls if c[2] == "describe_snapshots"}
        assert regions == {"eu-west-3", "us-east-1"}

    async def test_no_region_fails_instead_of_passing(self) -> None:
        with pytest.raises(CheckFailedError):
            await PublicSnapshot().run(context(snapshot_account(), regions=()))


# --------------------------------------------------------------- AWS-03 / 04


def sg(group_id: str, perms: list[dict[str, Any]], name: str = "web") -> dict[str, Any]:
    return {"GroupId": group_id, "GroupName": name, "VpcId": "vpc-1", "IpPermissions": perms}


def tcp(port_from: int, port_to: int, *cidrs: str, v6: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "IpProtocol": "tcp",
        "FromPort": port_from,
        "ToPort": port_to,
        "IpRanges": [{"CidrIp": c} for c in cidrs],
        "Ipv6Ranges": [{"CidrIpv6": c} for c in v6],
    }


def sg_account(groups: list[dict[str, Any]], attached: dict[str, int] | None = None) -> FakeAws:
    aws = FakeAws()
    aws.on("ec2", "describe_security_groups", {"SecurityGroups": groups})
    enis = [
        {"NetworkInterfaceId": f"eni-{gid}-{i}", "Groups": [{"GroupId": gid}]}
        for gid, count in (attached or {}).items()
        for i in range(count)
    ]
    aws.on("ec2", "describe_network_interfaces", {"NetworkInterfaces": enis})
    return aws


class TestOpenRemoteAdmin:
    async def test_ssh_open_to_world_on_attached_group(self) -> None:
        aws = sg_account([sg("sg-1", [tcp(22, 22, "0.0.0.0/0")])], attached={"sg-1": 2})

        [draft] = await OpenRemoteAdmin().run(context(aws))

        _assert_complete(draft)
        assert draft.severity is None  # high
        assert draft.monthly_cost.amount == 0
        assert draft.evidence["cost"]["status"] == "not_billed"
        assert draft.evidence["exposed_ports"] == {"22": "SSH"}
        assert draft.evidence["attached_interfaces"] == 2
        assert "revoke-security-group-ingress --group-id sg-1" in draft.fix_guidance.cli
        assert (
            '"FromPort":22,"ToPort":22,"IpRanges":[{"CidrIp":"0.0.0.0/0"}]'
            in draft.fix_guidance.cli
        )

    async def test_restricted_source_is_clean(self) -> None:
        aws = sg_account([sg("sg-1", [tcp(22, 22, "203.0.113.0/24"), tcp(443, 443, "0.0.0.0/0")])])
        assert await OpenRemoteAdmin().run(context(aws)) == []
        assert aws.count("describe_network_interfaces") == 0

    async def test_unattached_group_is_low(self) -> None:
        aws = sg_account([sg("sg-1", [tcp(3389, 3389, v6=("::/0",))])])
        [draft] = await OpenRemoteAdmin().run(context(aws))
        assert draft.severity is Severity.LOW
        assert '"Ipv6Ranges":[{"CidrIpv6":"::/0"}]' in draft.fix_guidance.cli

    def test_all_traffic_rule_and_port_ranges(self) -> None:
        everything = sg("sg", [{"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}])
        [rule] = open_rules(everything, {22: "SSH", 3389: "RDP"})
        assert rule.exposed_ports == (22, 3389)
        assert rule.as_permission() == {"IpProtocol": "-1", "IpRanges": [{"CidrIp": "0.0.0.0/0"}]}

        wide = sg("sg", [tcp(20, 30, "0.0.0.0/0")])
        assert open_rules(wide, {22: "SSH", 3389: "RDP"})[0].exposed_ports == (22,)
        udp = sg("sg", [{**tcp(22, 22, "0.0.0.0/0"), "IpProtocol": "udp"}])
        assert open_rules(udp, {22: "SSH"}) == []


class TestOpenDatabasePort:
    async def test_postgres_open_to_world(self) -> None:
        aws = sg_account([sg("sg-db", [tcp(5432, 5432, "0.0.0.0/0")])], attached={"sg-db": 1})

        [draft] = await OpenDatabasePort().run(context(aws))

        _assert_complete(draft)
        assert draft.severity is None  # critical
        assert draft.evidence["exposed_ports"] == {"5432": "PostgreSQL"}

    async def test_ssh_only_is_not_a_database_finding(self) -> None:
        aws = sg_account([sg("sg-1", [tcp(22, 22, "0.0.0.0/0")])], attached={"sg-1": 1})
        assert await OpenDatabasePort().run(context(aws)) == []

    async def test_throttling_beyond_retries_fails(self) -> None:
        aws = sg_account([])
        aws.on("ec2", "describe_security_groups", client_error("RequestLimitExceeded"))
        check = OpenDatabasePort()
        caller = check.caller()

        async def no_wait(_seconds: float) -> None:
            return None

        caller._sleep = no_wait  # noqa: SLF001
        check.caller = lambda: caller  # type: ignore[method-assign]
        with pytest.raises(CheckFailedError) as raised:
            await check.run(context(aws))
        assert raised.value.code == "RequestLimitExceeded"
        assert aws.count("describe_security_groups") == 5  # 1 + 4 extra attempts


# --------------------------------------------------------------------- AWS-05


def rds_account(
    *,
    public: bool = True,
    sg_open: bool = False,
    status: str = "available",
    engine: str = "postgres",
) -> FakeAws:
    aws = FakeAws()
    instance = {
        "DBInstanceIdentifier": "orders-db",
        "DBInstanceArn": "arn:aws:rds:eu-west-3:123456789012:db:orders-db",
        "DBInstanceClass": "db.t3.micro",
        "Engine": engine,
        "DBInstanceStatus": status,
        "PubliclyAccessible": public,
        "MultiAZ": False,
        "AllocatedStorage": 20,
        "StorageType": "gp3",
        "Endpoint": {"Address": "orders-db.xyz.eu-west-3.rds.amazonaws.com", "Port": 5432},
        "VpcSecurityGroups": [{"VpcSecurityGroupId": "sg-db"}],
        "TagList": [{"Key": "Environment", "Value": "prod"}],
    }
    aws.on("rds", "describe_db_instances", {"DBInstances": [instance]})
    source = "0.0.0.0/0" if sg_open else "10.0.0.0/16"
    aws.on(
        "ec2",
        "describe_security_groups",
        {"SecurityGroups": [sg("sg-db", [tcp(5432, 5432, source)])]},
    )

    def products(**params: Any) -> Any:
        family = next(f["Value"] for f in params["Filters"] if f["Field"] == "productFamily")
        if family == "Database Instance":
            return price_list(
                ("0.022", {"usagetype": "EUW3-InstanceUsage:db.t3.micro"}),
                ("0.022", {"usagetype": "EUW3-UnusedBox:db.t3.micro"}),
            )
        return price_list(
            ("0.133", {"databaseEngine": "PostgreSQL"}),
            ("0.20", {"databaseEngine": "Aurora PostgreSQL"}),
        )

    aws.on("pricing", "get_products", products)
    return aws


class TestPublicRdsInstance:
    async def test_public_instance_with_cost(self) -> None:
        [draft] = await PublicRdsInstance().run(context(rds_account()))

        _assert_complete(draft)
        assert draft.severity is None  # high
        # 730 h x 0.022 + 20 GB x 0.133 (the Aurora storage price is filtered out)
        assert draft.monthly_cost.amount == Decimal("18.72")
        assert "--no-publicly-accessible" in draft.fix_guidance.cli
        assert draft.resource.tags == {"Environment": "prod"}

    async def test_private_instance_is_clean(self) -> None:
        aws = rds_account(public=False)
        assert await PublicRdsInstance().run(context(aws)) == []
        assert aws.count("describe_security_groups") == 0

    async def test_open_security_group_raises_to_critical(self) -> None:
        [draft] = await PublicRdsInstance().run(context(rds_account(sg_open=True)))
        assert draft.severity is Severity.CRITICAL
        assert draft.evidence["security_groups_open_to_internet_on_port"] == ["sg-db"]

    async def test_stopped_instance_counts_storage_only(self) -> None:
        [draft] = await PublicRdsInstance().run(context(rds_account(status="stopped")))
        assert draft.monthly_cost.amount == Decimal("2.66")

    async def test_unpriced_engine_is_unavailable_not_guessed(self) -> None:
        [draft] = await PublicRdsInstance().run(context(rds_account(engine="sqlserver-se")))
        assert draft.monthly_cost.amount == 0
        assert draft.evidence["cost"]["status"] == "unavailable"


# --------------------------------------------------------------------- AWS-13


ZONE = {"Id": "/hostedzone/Z123", "Name": "acme.com.", "Config": {"PrivateZone": False}}


def dns_account(records: list[dict[str, Any]], zone: dict[str, Any] = ZONE) -> FakeAws:
    aws = FakeAws()
    aws.on("route53", "list_hosted_zones", {"HostedZones": [zone], "IsTruncated": False})
    aws.on(
        "route53",
        "list_resource_record_sets",
        {"ResourceRecordSets": records, "IsTruncated": False},
    )
    aws.on("s3", "list_buckets", {"Buckets": [{"Name": "www.acme.com"}]})
    aws.on("s3", "head_bucket", client_error("404", "HeadBucket"))
    aws.on(
        "elasticbeanstalk",
        "describe_environments",
        {"Environments": [{"CNAME": "live.eu-west-3.elasticbeanstalk.com"}]},
    )
    aws.on("ec2", "describe_addresses", {"Addresses": [{"PublicIp": "13.38.0.10"}]})
    aws.on("ec2", "describe_network_interfaces", {"NetworkInterfaces": []})
    return aws


def cname(name: str, value: str) -> dict[str, Any]:
    return {"Name": name, "Type": "CNAME", "TTL": 300, "ResourceRecords": [{"Value": value}]}


def a_record(name: str, ip: str) -> dict[str, Any]:
    return {"Name": name, "Type": "A", "TTL": 300, "ResourceRecords": [{"Value": ip}]}


IP_RANGES = {
    "prefixes": [
        {"ip_prefix": "13.38.0.0/16", "region": "eu-west-3", "service": "EC2"},
        {"ip_prefix": "3.80.0.0/12", "region": "us-east-1", "service": "EC2"},
    ]
}


async def _ranges() -> dict[str, Any]:
    return IP_RANGES


def dns_check(resolves: bool = False) -> DanglingDnsRecord:
    async def resolver(_name: str) -> bool:
        return resolves

    return DanglingDnsRecord(ip_ranges=_ranges, resolver=resolver)


class TestDanglingDnsRecord:
    async def test_cname_to_missing_s3_website(self) -> None:
        record = cname("old.acme.com.", "old.acme.com.s3-website.eu-west-3.amazonaws.com")
        aws = dns_account([record])

        [draft] = await dns_check().run(context(aws))

        _assert_complete(draft)
        assert draft.resource.resource_id == "Z123/old.acme.com./CNAME"
        assert draft.evidence["target_kind"] == "s3_website"
        assert draft.fix_guidance.reversible is False
        assert draft.fix_guidance.prerequisites
        assert "--hosted-zone-id Z123" in draft.fix_guidance.cli
        assert '"Action":"DELETE"' in draft.fix_guidance.cli

    async def test_quote_in_a_record_cannot_add_a_command(self) -> None:
        record = cname("old.acme.com.", "old.acme.com.s3-website.eu-west-3.amazonaws.com")
        record |= {"SetIdentifier": "blue'; touch /tmp/pwned; echo '", "Weight": 1}

        [draft] = await dns_check().run(context(dns_account([record])))

        # The shell sees one command, whose last argument is the untouched JSON.
        words = shlex.split(draft.fix_guidance.cli)
        assert words[:3] == ["aws", "route53", "change-resource-record-sets"]
        assert len(words) == 7
        change = json.loads(words[-1])["Changes"][0]["ResourceRecordSet"]
        assert change["SetIdentifier"] == record["SetIdentifier"]

    async def test_healthy_records_are_clean(self) -> None:
        records = [
            cname("www.acme.com.", "www.acme.com.s3-website-eu-west-3.amazonaws.com"),  # own bucket
            cname("app.acme.com.", "live.eu-west-3.elasticbeanstalk.com"),  # own environment
            a_record("api.acme.com.", "13.38.0.10"),  # own Elastic IP
            a_record("mail.acme.com.", "198.51.100.7"),  # not an AWS address
            {
                "Name": "acme.com.",
                "Type": "MX",
                "TTL": 300,
                "ResourceRecords": [{"Value": "10 mx"}],
            },
        ]
        assert await dns_check().run(context(dns_account(records))) == []

    async def test_bucket_owned_elsewhere_is_not_dangling(self) -> None:
        aws = dns_account(
            [cname("cdn.acme.com.", "cdn.acme.com.s3-website.eu-west-3.amazonaws.com")]
        )
        aws.on("s3", "head_bucket", client_error("403", "HeadBucket"))
        assert await dns_check().run(context(aws)) == []

    async def test_alias_to_s3_website_with_missing_bucket(self) -> None:
        record = {
            "Name": "promo.acme.com.",
            "Type": "A",
            "AliasTarget": {
                "HostedZoneId": "Z3R1K369G5AVDG",
                "DNSName": "s3-website.eu-west-3.amazonaws.com.",
                "EvaluateTargetHealth": False,
            },
        }
        [draft] = await dns_check().run(context(dns_account([record])))
        assert draft.evidence["target"] == "s3-website.eu-west-3.amazonaws.com."

    async def test_beanstalk_cname_gone(self) -> None:
        record = cname("beta.acme.com.", "beta-old.eu-west-3.elasticbeanstalk.com")
        [draft] = await dns_check(resolves=False).run(context(dns_account([record])))
        assert draft.evidence["target_kind"] == "elastic_beanstalk"

        assert await dns_check(resolves=True).run(context(dns_account([record]))) == []

    async def test_released_elastic_ip(self) -> None:
        [draft] = await dns_check().run(
            context(dns_account([a_record("vpn.acme.com.", "13.38.4.4")]))
        )
        assert draft.evidence["target_kind"] == "ec2_ip"

    async def test_aws_ip_of_an_unscanned_region_is_not_flagged(self) -> None:
        aws = dns_account([a_record("old.acme.com.", "3.81.0.1")])  # us-east-1, not scanned
        assert await dns_check().run(context(aws)) == []

    async def test_private_zones_are_skipped(self) -> None:
        private = {**ZONE, "Config": {"PrivateZone": True}}
        aws = dns_account([a_record("db.internal.", "13.38.4.4")], zone=private)
        assert await dns_check().run(context(aws)) == []
        assert aws.count("list_resource_record_sets") == 0

    async def test_ip_ranges_unreachable_fails_the_control(self) -> None:
        async def broken() -> dict[str, Any]:
            raise OSError("network down")

        check = DanglingDnsRecord(ip_ranges=broken)
        with pytest.raises(CheckFailedError) as raised:
            await check.run(context(dns_account([a_record("x.acme.com.", "13.38.4.4")])))
        assert raised.value.code == "IpRangesUnavailable"
