"""V0-11, second half: AWS-06 to AWS-12, each on a positive and a negative case."""

import json
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.aws import POSTURE_CHECKS
from app.checks.aws.audit_logs import CloudTrailDisabledCheck, GuardDutyDisabledCheck
from app.checks.aws.encryption import UnencryptedStorageCheck
from app.checks.aws.iam import ConsoleUserWithoutMfaCheck, RootAccountCheck, StaleAccessKeyCheck
from app.checks.aws.secrets import LambdaPlaintextSecretCheck, detect_secret
from app.checks.engine import FindingDraft, persist_drafts, registry, sync_controls
from app.checks.engine.base import CheckFailedError
from app.checks.engine.runner import run_checks
from app.domain.enums import ACCOUNT_RESOURCE_TYPE, ActionType, DowntimeRisk
from app.domain.money import Money
from app.models.finding import Finding, Resource
from tests.checks.aws_fakes import FakeAws, client_error, context, no_prices, price_list
from tests.factories import FX, make_tenant

NOW = datetime(2027, 1, 15, 12, 0, 0)

REPORT_HEADER = (
    "user,arn,user_creation_time,password_enabled,password_last_used,mfa_active,"
    "access_key_1_active,access_key_1_last_rotated,access_key_2_active,access_key_2_last_rotated"
)


def _ago(days: int) -> str:
    return (NOW - timedelta(days=days)).replace(tzinfo=UTC).isoformat()


def _now() -> datetime:
    return NOW


async def _no_wait(_: float) -> None:
    return None


def _root(mfa: str = "true", last_used: str = "N/A", key_1: str = "false") -> str:
    return (
        f"<root_account>,arn:aws:iam::123456789012:root,{_ago(900)},not_supported,"
        f"{last_used},{mfa},{key_1},N/A,false,N/A"
    )


def _user(name: str, console: bool, mfa: bool) -> str:
    password = "true" if console else "false"
    return (
        f"{name},arn:aws:iam::123456789012:user/{name},{_ago(300)},{password},"
        f"{_ago(2) if console else 'N/A'},{str(mfa).lower()},false,N/A,false,N/A"
    )


def _report(*rows: str) -> FakeAws:
    content = "\n".join([REPORT_HEADER, *rows]).encode()
    return (
        FakeAws()
        .on("iam", "generate_credential_report", {"State": "COMPLETE"})
        .on("iam", "get_credential_report", {"Content": content, "ReportFormat": "text/csv"})
    )


def _blob(draft: FindingDraft) -> str:
    """Everything a finding would store, as text."""
    return json.dumps(draft.evidence, default=str) + draft.fix_guidance.model_dump_json()


class TestSpecs:
    def test_ids_registration_and_permissions(self) -> None:
        assert [c.spec.id for c in POSTURE_CHECKS] == [f"AWS-{n:02d}" for n in range(6, 13)]
        for check_class in POSTURE_CHECKS:
            spec = check_class.spec
            assert spec.id in registry
            assert spec.action_type is ActionType.SECURE
            assert spec.title_en and spec.title_fr and spec.title_en != spec.title_fr
            assert check_class.required_actions
            assert "lambda:GetFunction" not in check_class.required_actions


# --- AWS-06 Root account -----------------------------------------------------


class TestRootAccount:
    async def _run(self, row: str) -> list[FindingDraft]:
        return await RootAccountCheck(now=_now, sleep=_no_wait).run(context(_report(row)))

    async def test_root_without_mfa(self) -> None:
        [draft] = await self._run(_root(mfa="false"))
        assert draft.resource.resource_type == ACCOUNT_RESOURCE_TYPE
        assert draft.resource.resource_id == "123456789012"
        assert draft.evidence["reasons"] == ["no_mfa"]
        assert draft.monthly_cost == draft.monthly_saving == Money.zero("USD")

    async def test_root_used_recently_and_with_keys(self) -> None:
        [draft] = await self._run(_root(last_used=_ago(3), key_1="true"))
        assert draft.evidence["reasons"] == ["used_recently", "access_keys"]
        assert draft.evidence["active_access_keys"] == 1
        assert "Security credentials" in draft.fix_guidance.cli

    async def test_root_with_mfa_unused_no_keys_is_clean(self) -> None:
        assert await self._run(_root(last_used=_ago(400))) == []

    async def test_report_never_ready_fails(self) -> None:
        aws = FakeAws().on("iam", "generate_credential_report", {"State": "INPROGRESS"})
        with pytest.raises(CheckFailedError) as raised:
            await RootAccountCheck(now=_now, sleep=_no_wait).run(context(aws))
        assert raised.value.code == "ReportNotReady"

    async def test_access_denied_fails(self) -> None:
        aws = FakeAws().on("iam", "generate_credential_report", client_error("AccessDenied"))
        with pytest.raises(CheckFailedError) as raised:
            await RootAccountCheck(now=_now, sleep=_no_wait).run(context(aws))
        assert raised.value.code == "AccessDenied"


# --- AWS-07 Console user without MFA ----------------------------------------


class TestConsoleUserWithoutMfa:
    async def test_console_user_without_mfa(self) -> None:
        aws = _report(
            _root(mfa="false"),  # the root is AWS-06's job
            _user("alice", console=True, mfa=False),
            _user("bob", console=True, mfa=True),
            _user("ci", console=False, mfa=False),
        )
        drafts = await ConsoleUserWithoutMfaCheck(sleep=_no_wait).run(context(aws))
        assert [d.resource.name for d in drafts] == ["alice"]
        [draft] = drafts
        assert draft.resource.resource_id == "arn:aws:iam::123456789012:user/alice"
        assert draft.resource.resource_type == "iam_user"
        assert "aws iam enable-mfa-device --user-name alice" in draft.fix_guidance.cli
        assert draft.fix_guidance.reversible is True

    async def test_everyone_has_mfa_is_clean(self) -> None:
        aws = _report(_root(), _user("bob", console=True, mfa=True))
        assert await ConsoleUserWithoutMfaCheck(sleep=_no_wait).run(context(aws)) == []

    async def test_crafted_user_name_is_quoted_in_the_cli(self) -> None:
        # IAM names allow +=,.@_- only, but the suggested command must not trust that.
        aws = _report(_user("x;rm -rf ~", console=True, mfa=False))
        [draft] = await ConsoleUserWithoutMfaCheck(sleep=_no_wait).run(context(aws))
        assert "--user-name 'x;rm -rf ~'" in draft.fix_guidance.cli


# --- AWS-08 Stale access keys ------------------------------------------------


def _key(key_id: str, created_days: int, status: str = "Active") -> dict[str, Any]:
    return {
        "AccessKeyId": key_id,
        "Status": status,
        "CreateDate": NOW.replace(tzinfo=UTC) - timedelta(days=created_days),
    }


def _keys(keys: list[dict[str, Any]], last_used: dict[str, str | None]) -> FakeAws:
    def last_used_of(AccessKeyId: str) -> dict[str, Any]:  # noqa: N803
        date = last_used[AccessKeyId]
        return {"AccessKeyLastUsed": {"LastUsedDate": date} if date else {"Region": "N/A"}}

    return (
        FakeAws()
        .on(
            "iam",
            "list_users",
            {"Users": [{"UserName": "deploy", "Arn": "arn:aws:iam::1:user/deploy"}]},
        )
        .on("iam", "list_access_keys", {"AccessKeyMetadata": keys, "IsTruncated": False})
        .on("iam", "get_access_key_last_used", last_used_of)
    )


class TestStaleAccessKey:
    async def test_old_unused_key(self) -> None:
        aws = _keys([_key("AKIAOLD0000000000001", 400)], {"AKIAOLD0000000000001": _ago(200)})
        [draft] = await StaleAccessKeyCheck(now=_now).run(context(aws))
        assert draft.resource.resource_id == "AKIAOLD0000000000001"
        assert draft.evidence["reasons"] == ["unused", "not_rotated"]
        assert "--status Inactive" in draft.fix_guidance.cli

    async def test_used_but_not_rotated(self) -> None:
        aws = _keys([_key("AKIAUSED000000000001", 200)], {"AKIAUSED000000000001": _ago(1)})
        [draft] = await StaleAccessKeyCheck(now=_now).run(context(aws))
        assert draft.evidence["reasons"] == ["not_rotated"]
        assert "aws iam create-access-key --user-name deploy" in draft.fix_guidance.cli

    async def test_never_used_old_key(self) -> None:
        aws = _keys([_key("AKIANEVER00000000001", 120)], {"AKIANEVER00000000001": None})
        [draft] = await StaleAccessKeyCheck(now=_now).run(context(aws))
        assert "never_used" in draft.evidence["reasons"]

    async def test_recent_key_and_inactive_key_are_clean(self) -> None:
        aws = _keys(
            [_key("AKIANEW0000000000001", 10), _key("AKIAOFF0000000000001", 900, "Inactive")],
            {"AKIANEW0000000000001": _ago(1), "AKIAOFF0000000000001": None},
        )
        assert await StaleAccessKeyCheck(now=_now).run(context(aws)) == []
        assert aws.count("get_access_key_last_used") == 1


# --- AWS-09 CloudTrail -------------------------------------------------------


def _trail(name: str, multi: bool) -> dict[str, Any]:
    return {
        "Name": name,
        "TrailARN": f"arn:aws:cloudtrail:eu-west-1:123456789012:trail/{name}",
        "HomeRegion": "eu-west-1",
        "IsMultiRegionTrail": multi,
    }


ALL_MANAGEMENT = {"EventSelectors": [{"ReadWriteType": "All", "IncludeManagementEvents": True}]}


def _cloudtrail(
    trails: list[dict[str, Any]],
    logging_by_arn: dict[str, bool],
    selectors: dict[str, Any] = ALL_MANAGEMENT,
) -> FakeAws:
    return (
        FakeAws()
        .on("cloudtrail", "describe_trails", {"trailList": trails})
        .on("cloudtrail", "get_trail_status", lambda **p: {"IsLogging": logging_by_arn[p["Name"]]})
        .on("cloudtrail", "get_event_selectors", selectors)
    )


class TestCloudTrail:
    async def test_no_trail(self) -> None:
        [draft] = await CloudTrailDisabledCheck().run(context(_cloudtrail([], {})))
        assert draft.resource.resource_type == ACCOUNT_RESOURCE_TYPE
        assert draft.evidence["reason"] == "no_trail"
        assert "--is-multi-region-trail" in draft.fix_guidance.cli

    async def test_multi_region_trail_stopped(self) -> None:
        trail = _trail("main", multi=True)
        [draft] = await CloudTrailDisabledCheck().run(
            context(_cloudtrail([trail], {trail["TrailARN"]: False}))
        )
        assert draft.evidence["reason"] == "no_multi_region_trail_logging"

    async def test_single_region_trail_is_not_enough(self) -> None:
        trail = _trail("local", multi=False)
        aws = _cloudtrail([trail], {trail["TrailARN"]: True})
        assert len(await CloudTrailDisabledCheck().run(context(aws))) == 1

    async def test_multi_region_trail_logging_is_clean(self) -> None:
        trail = _trail("main", multi=True)
        aws = _cloudtrail([trail], {trail["TrailARN"]: True})
        assert await CloudTrailDisabledCheck().run(context(aws)) == []
        # Shadow trails are requested so a trail homed elsewhere is seen.
        [describe] = [c for c in aws.calls if c[2] == "describe_trails"]
        assert describe[3] == {"includeShadowTrails": True}

    @pytest.mark.parametrize(
        "selectors",
        [
            # Data events only.
            {"EventSelectors": [{"ReadWriteType": "All", "IncludeManagementEvents": False}]},
            # Writes only.
            {"EventSelectors": [{"ReadWriteType": "WriteOnly", "IncludeManagementEvents": True}]},
            # Advanced selector keeping reads only.
            {
                "AdvancedEventSelectors": [
                    {
                        "FieldSelectors": [
                            {"Field": "eventCategory", "Equals": ["Management"]},
                            {"Field": "readOnly", "Equals": ["true"]},
                        ]
                    }
                ]
            },
        ],
    )
    async def test_trail_dropping_management_events_is_a_finding(
        self, selectors: dict[str, Any]
    ) -> None:
        trail = _trail("main", multi=True)
        aws = _cloudtrail([trail], {trail["TrailARN"]: True}, selectors)
        [draft] = await CloudTrailDisabledCheck().run(context(aws))
        assert draft.evidence["reason"] == "management_events_not_logged"

    async def test_advanced_selector_with_all_management_events_is_clean(self) -> None:
        trail = _trail("main", multi=True)
        selectors = {
            "AdvancedEventSelectors": [
                {"FieldSelectors": [{"Field": "eventCategory", "Equals": ["Management"]}]}
            ]
        }
        aws = _cloudtrail([trail], {trail["TrailARN"]: True}, selectors)
        assert await CloudTrailDisabledCheck().run(context(aws)) == []


# --- AWS-10 GuardDuty --------------------------------------------------------


def _guardduty(by_region: dict[str, dict[str, str]], regions: tuple[str, ...]) -> FakeAws:
    """``by_region``: detector id -> status, per region."""
    aws = FakeAws()
    for region in regions:
        detectors = by_region.get(region, {})
        aws.on("guardduty", "list_detectors", {"DetectorIds": list(detectors)}, region=region)
        aws.on(
            "guardduty",
            "get_detector",
            lambda DetectorId, d=detectors: {"Status": d[DetectorId]},  # noqa: N803
            region=region,
        )
    return aws


class TestGuardDuty:
    async def test_missing_and_suspended_regions(self) -> None:
        regions = ("eu-west-1", "eu-west-3", "us-east-1")
        aws = _guardduty({"eu-west-1": {"d1": "ENABLED"}, "eu-west-3": {"d3": "DISABLED"}}, regions)
        [draft] = await GuardDutyDisabledCheck().run(context(aws, regions=regions))
        assert draft.resource.resource_type == ACCOUNT_RESOURCE_TYPE
        assert draft.evidence["regions_without_detector"] == ["us-east-1"]
        assert draft.evidence["regions_suspended"] == ["eu-west-3"]
        cli = draft.fix_guidance.cli.splitlines()
        assert "aws guardduty create-detector --enable --region us-east-1" in cli
        assert "aws guardduty update-detector --detector-id d3 --enable --region eu-west-3" in cli

    async def test_enabled_everywhere_is_clean(self) -> None:
        aws = _guardduty({"eu-west-3": {"d3": "ENABLED"}}, ("eu-west-3",))
        assert await GuardDutyDisabledCheck().run(context(aws)) == []

    async def test_access_denied_is_not_a_clean_result(self) -> None:
        aws = FakeAws().on("guardduty", "list_detectors", client_error("AccessDeniedException"))
        with pytest.raises(CheckFailedError):
            await GuardDutyDisabledCheck().run(context(aws))

    async def test_no_region_fails(self) -> None:
        with pytest.raises(CheckFailedError):
            await GuardDutyDisabledCheck().run(context(FakeAws(), regions=()))


# --- AWS-11 Encryption -------------------------------------------------------


def _prices(**params: Any) -> dict[str, Any]:
    if params["ServiceCode"] == "AmazonEC2":
        # AWS lists a multi-AZ price next to the usual one.
        return price_list(
            ("0.0920000000", {"usagetype": "EUW3-EBS:VolumeUsage.gp3"}),
            ("0.1840000000", {"usagetype": "EUW3-EBS:VolumeUsage.MULTI_AZ_1.gp3"}),
        )
    return no_prices()


def _storage(volumes: list[dict[str, Any]], databases: list[dict[str, Any]]) -> FakeAws:
    return (
        FakeAws()
        .on("ec2", "describe_volumes", {"Volumes": volumes})
        .on("rds", "describe_db_instances", {"DBInstances": databases})
        .on("pricing", "get_products", _prices)
    )


class TestUnencryptedStorage:
    async def test_unencrypted_volume_and_database(self) -> None:
        volume = {
            "VolumeId": "vol-0abc",
            "Size": 100,
            "VolumeType": "gp3",
            "Encrypted": False,
            "State": "in-use",
            "AvailabilityZone": "eu-west-3a",
            "Attachments": [{"InstanceId": "i-123"}],
            "Tags": [{"Key": "Name", "Value": "api-data"}, {"Key": "env", "Value": "prod"}],
        }
        database = {
            "DBInstanceIdentifier": "orders",
            "DBInstanceArn": "arn:aws:rds:eu-west-3:123456789012:db:orders",
            "StorageEncrypted": False,
            "Engine": "postgres",
            "DBInstanceClass": "db.t4g.micro",
            "StorageType": "gp3",
            "AllocatedStorage": 20,
        }
        vol_draft, db_draft = await UnencryptedStorageCheck().run(
            context(_storage([volume], [database]))
        )

        assert vol_draft.resource.resource_id == "vol-0abc"
        assert vol_draft.resource.tags == {"Name": "api-data", "env": "prod"}
        assert vol_draft.monthly_cost == Money(Decimal("9.20"), "USD")  # 100 GB x 0.092
        assert vol_draft.evidence["cost"]["status"] == "estimated"
        assert vol_draft.monthly_saving == Money.zero("USD")
        assert vol_draft.fix_guidance.downtime_risk is DowntimeRisk.MEDIUM
        assert "--volume-id vol-0abc --region eu-west-3" in vol_draft.fix_guidance.cli

        assert db_draft.resource.resource_type == "rds_instance"
        # No RDS price in the fake: unavailable, never guessed.
        assert db_draft.monthly_cost == Money.zero("USD")
        assert db_draft.evidence["cost"]["status"] == "unavailable"
        assert db_draft.fix_guidance.reversible is False

    async def test_encrypted_storage_is_clean(self) -> None:
        aws = _storage([], [{"DBInstanceIdentifier": "orders", "StorageEncrypted": True}])
        assert await UnencryptedStorageCheck().run(context(aws)) == []
        [volumes_call] = [c for c in aws.calls if c[2] == "describe_volumes"]
        assert volumes_call[3]["Filters"] == [{"Name": "encrypted", "Values": ["false"]}]


# --- AWS-12 Lambda secrets ---------------------------------------------------

AWS_KEY = "AKIAIOSFODNN7EXAMPLE"
DB_PASSWORD = "S3cr3t-P4ssw0rd!"
CONN = "postgres://app:hunter2hunter2@db.internal:5432/app"
FUNCTION_ARN = "arn:aws:lambda:eu-west-3:123456789012:function:billing-sync"

SECRET_ENV = {
    "AWS_ACCESS_KEY_ID": AWS_KEY,
    "DB_PASSWORD": DB_PASSWORD,
    "DATABASE_URL": CONN,
    "LOG_LEVEL": "info",
}
CLEAN_ENV = {
    "DB_PASSWORD_SECRET_ARN": "arn:aws:secretsmanager:eu-west-3:1:secret:db",
    "API_TOKEN": "{{resolve:secretsmanager:api}}",
    "TOKEN_TTL": "3600",
    "SECRET_NAME": "prod/db",
    "LOG_LEVEL": "debug",
}


def _lambda(env: dict[str, str]) -> FakeAws:
    def configuration(FunctionName: str) -> dict[str, Any]:  # noqa: N803
        assert FunctionName == FUNCTION_ARN
        return {
            "FunctionName": "billing-sync",
            "FunctionArn": FUNCTION_ARN,
            "Runtime": "python3.12",
            "Environment": {"Variables": dict(env)},
        }

    # lambda:get_function (code download link) is deliberately not described:
    # calling it would fail the test.
    listing = {
        "Functions": [
            {
                "FunctionName": "billing-sync",
                "FunctionArn": FUNCTION_ARN,
                "Environment": {"Variables": dict(env)},
            }
        ]
    }
    return (
        FakeAws()
        .on("lambda", "list_functions", listing)
        .on("lambda", "get_function_configuration", configuration)
    )


class TestLambdaSecrets:
    async def test_detects_secrets_without_keeping_values(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        [draft] = await LambdaPlaintextSecretCheck().run(context(_lambda(SECRET_ENV)))

        assert draft.evidence["variables"] == [
            {"name": "AWS_ACCESS_KEY_ID", "pattern": "aws_access_key_id"},
            {"name": "DATABASE_URL", "pattern": "password_in_url"},
            {"name": "DB_PASSWORD", "pattern": "name:password"},
        ]
        assert draft.resource.resource_type == "lambda_function"
        assert draft.monthly_saving == Money.zero("USD")
        assert "update-function-configuration --function-name billing-sync" in (
            draft.fix_guidance.cli
        )
        stored = _blob(draft) + repr(draft)
        for value in (AWS_KEY, DB_PASSWORD, CONN, "hunter2", "S3cr3t"):
            assert value not in stored
            assert value not in caplog.text

    async def test_uses_get_function_configuration_never_get_function(self) -> None:
        aws = _lambda(SECRET_ENV)
        await LambdaPlaintextSecretCheck().run(context(aws))
        assert {call[2] for call in aws.calls} == {
            "list_functions",
            "get_function_configuration",
        }

    async def test_unreadable_variables_fail_instead_of_looking_clean(self) -> None:
        unreadable = {
            "FunctionName": "billing-sync",
            "FunctionArn": FUNCTION_ARN,
            "Environment": {
                "Error": {"ErrorCode": "KMSAccessDeniedException", "Message": "secret detail"}
            },
        }
        aws = _lambda({}).on("lambda", "get_function_configuration", unreadable)
        with pytest.raises(CheckFailedError) as raised:
            await LambdaPlaintextSecretCheck().run(context(aws))
        assert raised.value.code == "KMSAccessDeniedException"
        assert "secret detail" not in str(raised.value)

    async def test_a_customer_key_is_not_blamed_on_the_role(self) -> None:
        encrypted = {
            "FunctionName": "f",
            "FunctionArn": "arn:aws:lambda:eu-west-3:123456789012:function:f",
            "KMSKeyArn": "arn:aws:kms:eu-west-3:123456789012:key/customer",
            "Environment": {"Error": {"ErrorCode": "AccessDeniedException"}},
        }
        aws = _lambda({}).on("lambda", "get_function_configuration", encrypted)
        with pytest.raises(CheckFailedError) as raised:
            await LambdaPlaintextSecretCheck().run(context(aws))
        assert raised.value.code == "CustomerManagedKey"

    async def test_unreadable_function_does_not_hide_the_others(
        self, db_session: AsyncSession
    ) -> None:
        locked = FUNCTION_ARN + "-locked"

        def configuration(FunctionName: str) -> dict[str, Any]:  # noqa: N803
            environment: dict[str, Any] = {"Variables": {"DB_PASSWORD": DB_PASSWORD}}
            if FunctionName == locked:
                environment = {"Error": {"ErrorCode": "AccessDeniedException"}}
            return {
                "FunctionName": FunctionName.rsplit(":", 1)[-1],
                "FunctionArn": FunctionName,
                "Environment": environment,
            }

        aws = (
            FakeAws()
            .on(
                "lambda",
                "list_functions",
                {"Functions": [{"FunctionArn": locked}, {"FunctionArn": FUNCTION_ARN}]},
            )
            .on("lambda", "get_function_configuration", configuration)
        )
        tenant = await make_tenant(db_session, "partial@example.com")
        ctx = tenant.context(session=aws, regions=("eu-west-3",))
        result = await run_checks(db_session, ctx, [LambdaPlaintextSecretCheck()], FX)

        # The proven secret is stored, the control is still not complete.
        assert not result.complete
        assert result.runs[0].error == "AccessDeniedException"
        assert result.runs[0].findings == 1
        [finding] = (await db_session.execute(select(Finding))).scalars().all()
        assert finding.evidence["function"] == "billing-sync"

        # Later the function with the secret is unreadable too: nothing is
        # proven fixed, so the finding stays open.
        aws.on(
            "lambda",
            "get_function_configuration",
            lambda **p: {
                "FunctionArn": p["FunctionName"],
                "Environment": {"Error": {"ErrorCode": "AccessDeniedException"}},
            },
        )
        again = await run_checks(db_session, ctx, [LambdaPlaintextSecretCheck()], FX)
        assert again.resolved == 0
        await db_session.refresh(finding)
        assert finding.status == "open"

    async def test_function_deleted_meanwhile_is_skipped(self) -> None:
        aws = _lambda(SECRET_ENV).on(
            "lambda", "get_function_configuration", client_error("ResourceNotFoundException")
        )
        assert await LambdaPlaintextSecretCheck().run(context(aws)) == []

    async def test_references_and_settings_are_clean(self) -> None:
        assert await LambdaPlaintextSecretCheck().run(context(_lambda(CLEAN_ENV))) == []

    async def test_function_without_variables_is_clean(self) -> None:
        assert await LambdaPlaintextSecretCheck().run(context(_lambda({}))) == []


@pytest.mark.parametrize(
    ("name", "value", "label"),
    [
        ("ANY", "-----BEGIN RSA PRIVATE KEY-----\nMIIE", "private_key"),
        ("GH", "ghp_" + "a" * 36, "github_token"),
        ("SLACK", "xoxb-1234567890-abcdef", "slack_token"),
        ("PAY", "sk_live_" + "a" * 24, "stripe_secret_key"),
        ("LLM", "sk-ant-api03-" + "a" * 30, "anthropic_api_key"),
        ("LLM", "sk-proj-" + "a" * 30, "openai_api_key"),
        ("MAPS", "AIza" + "a" * 35, "google_api_key"),
        ("REDIS_URL", "redis://:s3cretpass@cache.internal:6379/0", "password_in_url"),
        ("BROKER_ENDPOINT", "amqp://app:s3cretpass@mq.internal:5672", "password_in_url"),
        ("STRIPE_API_KEY", "whatever-123456", "name:api_key"),
        ("client-secret", "abcdefgh12", "name:secret"),
        ("FEATURE_FLAG", "enabled", None),
        ("DB_PASSWORD", "", None),
        ("DB_PASSWORD", "changeme", None),
        ("JWT_SECRET_PATH", "/prod/jwt", None),
        ("PASSWORD_MIN_LENGTH", "12", None),
        ("AUTHOR", "Jane Doe Example", None),
    ],
)
def test_detect_secret(name: str, value: str, label: str | None) -> None:
    assert detect_secret(name, value) == label


# --- Engine integration ------------------------------------------------------


async def test_account_level_finding_is_stored_on_the_synthetic_account(
    db_session: AsyncSession,
) -> None:
    tenant = await make_tenant(db_session, "root@example.com")
    check = RootAccountCheck(now=_now, sleep=_no_wait)
    await sync_controls(db_session, [check])
    ctx = tenant.context(session=_report(_root(mfa="false")), regions=("eu-west-3",))

    [finding] = await persist_drafts(db_session, ctx, check.spec, await check.run(ctx), FX)
    # Same problem next scan: still one finding (dedup on the account resource).
    await persist_drafts(db_session, ctx, check.spec, await check.run(ctx), FX)

    resource = await db_session.get(Resource, finding.resource_id)
    assert resource is not None
    assert resource.resource_type == ACCOUNT_RESOURCE_TYPE
    assert resource.resource_id == tenant.account.account_identifier
    findings = (await db_session.execute(select(Finding))).scalars().all()
    assert len(findings) == 1
    assert findings[0].control_id == "AWS-06"
    assert findings[0].severity == "critical"
