"""Plumbing of the native AWS controls: retries, pagination, prices, the
engine run (failures never look clean), registration and permissions."""

import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.checks.aws  # noqa: F401 - registers the controls
from app.checks.aws import EXPOSURE_CHECKS
from app.checks.aws.client import AwsCaller
from app.checks.aws.permissions import is_granted
from app.checks.aws.pricing import PriceBook
from app.checks.aws.scan import NO_FX, run_aws_controls
from app.checks.aws.security_groups import OpenDatabasePort, OpenRemoteAdmin
from app.checks.engine import CheckRegistry, registry
from app.checks.engine.base import CheckFailedError
from app.checks.engine.runner import ControlRunStatus, run_checks
from app.domain.enums import FindingStatus
from app.domain.money import Money, convert
from app.models.finding import Control, Finding
from app.models.scan import Scan
from tests.checks.aws_fakes import FakeAws, client_error, no_prices, price_list
from tests.checks.test_aws_exposure import sg, sg_account, tcp
from tests.factories import make_tenant


async def _no_wait(_seconds: float) -> None:
    return None


class TestAwsCaller:
    async def test_throttling_is_retried_then_succeeds(self) -> None:
        answers: list[Any] = [client_error("Throttling"), client_error("SlowDown"), {"ok": True}]
        aws = FakeAws().on("ec2", "describe_regions", lambda **_: answers.pop(0))
        caller = AwsCaller("AWS-XX", sleep=_no_wait)
        async with aws.client("ec2", region_name="eu-west-3") as ec2:
            assert await caller.require(ec2, "describe_regions") == {"ok": True}
        assert aws.count("describe_regions") == 3

    async def test_absent_code_is_an_answer_other_codes_fail(self) -> None:
        aws = FakeAws().on("s3", "get_bucket_policy_status", client_error("NoSuchBucketPolicy"))
        caller = AwsCaller("AWS-01", sleep=_no_wait)
        async with aws.client("s3") as s3:
            assert (
                await caller.call(s3, "get_bucket_policy_status", absent=("NoSuchBucketPolicy",))
                is None
            )
            with pytest.raises(CheckFailedError) as raised:
                await caller.call(s3, "get_bucket_policy_status")
        assert raised.value.code == "NoSuchBucketPolicy"

    async def test_pagination_follows_tokens_and_retries_a_page(self) -> None:
        pages: dict[str | None, Any] = {
            None: {"SecurityGroups": [{"GroupId": "sg-1"}], "NextToken": "t2"},
            "t2": [client_error("RequestLimitExceeded"), {"SecurityGroups": [{"GroupId": "sg-2"}]}],
        }

        def handler(**params: Any) -> Any:
            page = pages[params.get("NextToken")]
            return page.pop(0) if isinstance(page, list) else page

        aws = FakeAws().on("ec2", "describe_security_groups", handler)
        caller = AwsCaller("AWS-03", sleep=_no_wait)
        async with aws.client("ec2", region_name="eu-west-3") as ec2:
            groups = await caller.collect(ec2, "describe_security_groups", "SecurityGroups")
        assert [g["GroupId"] for g in groups] == ["sg-1", "sg-2"]

    async def test_route53_multi_token_pagination(self) -> None:
        def handler(**params: Any) -> Any:
            if "StartRecordName" not in params:
                return {
                    "ResourceRecordSets": [{"Name": "a."}],
                    "IsTruncated": True,
                    "NextRecordName": "b.",
                    "NextRecordType": "A",
                }
            assert params["StartRecordType"] == "A"
            assert "StartRecordIdentifier" not in params
            return {"ResourceRecordSets": [{"Name": "b."}], "IsTruncated": False}

        aws = FakeAws().on("route53", "list_resource_record_sets", handler)
        caller = AwsCaller("AWS-13", sleep=_no_wait)
        async with aws.client("route53") as r53:
            records = await caller.collect(
                r53, "list_resource_record_sets", "ResourceRecordSets", HostedZoneId="Z1"
            )
        assert [r["Name"] for r in records] == ["a.", "b."]


class TestPriceBook:
    async def test_tiered_price_takes_the_first_tier_and_is_cached(self) -> None:
        aws = FakeAws().on("pricing", "get_products", price_list(("0.024", {}), begin_range="0"))
        book = PriceBook(aws)
        assert await book.s3_standard_gb_month("eu-west-3") == (Decimal("0.024"), None)
        assert await book.s3_standard_gb_month("eu-west-3") == (Decimal("0.024"), None)
        assert aws.count("get_products") == 1
        call = aws.calls[0][3]
        assert {"Type": "TERM_MATCH", "Field": "regionCode", "Value": "eu-west-3"} in call[
            "Filters"
        ]

    async def test_several_prices_are_ambiguous_not_averaged(self) -> None:
        aws = FakeAws().on(
            "pricing",
            "get_products",
            price_list(
                ("0.10", {"usagetype": "InstanceUsage:db.m5.large"}),
                ("0.12", {"usagetype": "InstanceUsage:db.m5.large"}),
            ),
        )
        price, reason = await PriceBook(aws).rds_instance_hour(
            "eu-west-3", "db.m5.large", "mysql", False
        )
        assert price is None
        assert reason and "several prices" in reason

    async def test_rds_instance_price_ignores_placeholders_and_picks_io_mode(self) -> None:
        # Shapes copied from the public AWS offer file of eu-west-3 (2026-12).
        products = price_list(
            ("0.299", {"usagetype": "EUW3-InstanceUsage:db.r6g.large"}),
            ("0.389", {"usagetype": "EUW3-InstanceUsageIOOptimized:db.r6g.large"}),
            ("0.500", {"usagetype": "EUW3-UnusedBox:db.r6g.large"}),
        )
        aws = FakeAws().on("pricing", "get_products", products)
        book = PriceBook(aws)
        standard = await book.rds_instance_hour(
            "eu-west-3", "db.r6g.large", "aurora-postgresql", True, "aurora"
        )
        optimized = await book.rds_instance_hour(
            "eu-west-3", "db.r6g.large", "aurora-postgresql", True, "aurora-iopt1"
        )
        assert standard == (Decimal("0.299"), None)
        assert optimized == (Decimal("0.389"), None)
        deployment = {f["Field"]: f["Value"] for f in aws.calls[0][3]["Filters"]}[
            "deploymentOption"
        ]
        assert deployment == "Single-AZ"  # Aurora is never priced Multi-AZ

    async def test_no_price_and_api_error_are_unavailable(self) -> None:
        empty = FakeAws().on("pricing", "get_products", no_prices())
        assert (await PriceBook(empty).ebs_snapshot_gb_month("eu-west-3"))[0] is None
        broken = FakeAws().on("pricing", "get_products", client_error("AccessDeniedException"))
        price, reason = await PriceBook(broken).ebs_snapshot_gb_month("eu-west-3")
        assert price is None
        assert reason == "price list error AccessDeniedException"


class TestEngineRun:
    async def test_failed_control_is_recorded_and_its_findings_stay_open(
        self, db_session: AsyncSession
    ) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        open_both = [sg("sg-1", [tcp(22, 22, "0.0.0.0/0"), tcp(5432, 5432, "0.0.0.0/0")])]
        first_scan = sg_account(open_both, attached={"sg-1": 1})
        checks = [OpenRemoteAdmin(), OpenDatabasePort()]
        ctx = tenant.context(session=first_scan, regions=("eu-west-3",))

        result = await run_checks(db_session, ctx, checks, NO_FX)
        assert result.complete
        assert [r.findings for r in result.runs] == [1, 1]

        # Next scan: rules closed, but AWS-04 now hits AccessDenied.
        clean = sg_account([sg("sg-1", [])])
        database_check = OpenDatabasePort()
        clean_but_denied = FakeAws()
        clean_but_denied.on(
            "ec2", "describe_security_groups", lambda **_: client_error("AccessDenied")
        )

        ctx_remote = tenant.context(session=clean, regions=("eu-west-3",))
        ctx_db = tenant.context(session=clean_but_denied, regions=("eu-west-3",))
        remote = await run_checks(db_session, ctx_remote, [OpenRemoteAdmin()], NO_FX)
        denied = await run_checks(db_session, ctx_db, [database_check], NO_FX)

        assert remote.complete and remote.resolved == 1
        assert not denied.complete
        assert denied.runs[0].status is ControlRunStatus.FAILED
        assert denied.runs[0].error == "AccessDenied"
        assert "AWS-04 (AccessDenied)" in (denied.error_summary() or "")

        statuses = {
            f.control_id: f.status for f in (await db_session.execute(select(Finding))).scalars()
        }
        assert statuses == {
            "AWS-03": FindingStatus.RESOLVED.value,
            "AWS-04": FindingStatus.OPEN.value,
        }

    async def test_scan_hook_notes_failures_on_the_scan(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "b@example.com")
        scan = Scan(cloud_account_id=tenant.account.id)
        db_session.add(scan)
        await db_session.flush()
        aws = FakeAws().on("ec2", "describe_security_groups", client_error("UnauthorizedOperation"))
        only_remote = CheckRegistry()
        only_remote.register(OpenRemoteAdmin())

        result = await run_aws_controls(
            db_session, tenant.account, scan, aws, ["eu-west-3"], checks=only_remote
        )

        assert not result.complete
        assert scan.engine_version
        assert scan.error_message == "Controls that could not run: AWS-03 (UnauthorizedOperation)"
        assert (await db_session.get(Control, "AWS-03")) is not None

    async def test_account_without_organization_runs_nothing_and_says_so(
        self, db_session: AsyncSession
    ) -> None:
        tenant = await make_tenant(db_session, "c@example.com")
        tenant.account.organization_id = None
        scan = Scan(cloud_account_id=tenant.account.id)
        result = await run_aws_controls(db_session, tenant.account, scan, FakeAws(), ["eu-west-3"])
        assert not result.complete
        assert len(result.failed) == len(EXPOSURE_CHECKS)
        assert scan.error_message and "AWS-01" in scan.error_message


class TestRegistration:
    def test_six_exposure_controls_registered_with_bilingual_titles(self) -> None:
        ids = {check.spec.id for check in registry.for_provider("aws")}
        assert {"AWS-01", "AWS-02", "AWS-03", "AWS-04", "AWS-05", "AWS-13"} <= ids
        for check_class in EXPOSURE_CHECKS:
            spec = check_class.spec
            assert spec.title_en and spec.title_fr and spec.title_en != spec.title_fr
            # The module docstring justifies the default severity.
            assert "severity" in (sys.modules[check_class.__module__].__doc__ or "")

    def test_registering_twice_is_harmless(self) -> None:
        before = len(registry)
        app.checks.aws.register_aws_checks()
        assert len(registry) == before

    def test_every_required_action_is_granted_by_the_role(self) -> None:
        for check_class in EXPOSURE_CHECKS:
            assert check_class.required_actions, check_class.spec.id
            missing = [a for a in check_class.required_actions if not is_granted(a)]
            assert missing == [], f"{check_class.spec.id} needs {missing}"


TEMPLATE = Path(__file__).resolve().parents[2] / "app/connection_templates/aws-cutcosts-role.yaml"


@pytest.mark.skipif(not TEMPLATE.exists(), reason="role template arrives with V0-04/V0-05")
def test_template_grants_what_the_controls_need() -> None:
    import fnmatch

    import yaml

    from app.checks.aws.permissions import EXPLICIT_GRANTS, MANAGED_POLICIES

    role = yaml.safe_load(TEMPLATE.read_text())["Resources"]["CutCostsReadOnlyRole"]["Properties"]
    assert set(MANAGED_POLICIES) <= set(role["ManagedPolicyArns"])
    allowed: set[str] = set()
    denied: list[str] = []
    for policy in role["Policies"]:
        for statement in policy["PolicyDocument"]["Statement"]:
            actions = statement["Action"]
            target = allowed if statement["Effect"] == "Allow" else denied
            if isinstance(target, set):
                target.update(actions)
            else:
                target.extend(actions)
    assert set(EXPLICIT_GRANTS) <= allowed
    for check_class in EXPOSURE_CHECKS:
        for action in check_class.required_actions:
            assert not any(fnmatch.fnmatchcase(action, d) for d in denied), action


def test_zero_converts_without_a_rate() -> None:
    assert convert(Money.zero("USD"), "EUR", NO_FX) == Money.zero("EUR")
    with pytest.raises(LookupError):
        convert(Money(Decimal("1"), "USD"), "EUR", NO_FX)
