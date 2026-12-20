"""Session factory: role accounts get refreshable assumed-role credentials."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.core.security import credential_encryption
from app.providers.aws import AWSProvider
from app.providers.aws_session import (
    AWSRoleError,
    RoleTarget,
    build_aws_session,
    parse_role_arn,
    verify_role,
)

ROLE_ARN = "arn:aws:iam::123456789012:role/CutCostsReadOnlyRole"


def role_account(**overrides):
    values = {
        "id": uuid.uuid4(),
        "connection_method": "role",
        "role_arn": ROLE_ARN,
        "external_id": "x" * 43,
        "credentials_encrypted": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def temporary(key: str, minutes: int) -> dict:
    return {
        "access_key": key,
        "secret_key": "secret",
        "token": "token",
        "expiry_time": (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat(),
    }


async def test_role_session_assumes_with_the_account_external_id() -> None:
    assume = AsyncMock(return_value=temporary("ASIAFIRST", 60))
    with patch("app.providers.aws_session._assume", assume):
        session = await build_aws_session(role_account())
        credentials = await session.get_credentials()
        frozen = await credentials.get_frozen_credentials()

    target = assume.await_args.args[0]
    assert target.role_arn == ROLE_ARN
    assert target.external_id == "x" * 43
    assert frozen.access_key == "ASIAFIRST"


async def test_role_session_refreshes_before_expiry() -> None:
    assume = AsyncMock(side_effect=[temporary("ASIAOLD", 1), temporary("ASIANEW", 60)])
    with patch("app.providers.aws_session._assume", assume):
        session = await build_aws_session(role_account())
        credentials = await session.get_credentials()
        frozen = await credentials.get_frozen_credentials()

    assert frozen.access_key == "ASIANEW"
    assert assume.await_count == 2


async def test_role_account_without_role_is_refused() -> None:
    with pytest.raises(AWSRoleError):
        await build_aws_session(role_account(role_arn=None))


async def test_legacy_account_still_scans_with_its_keys() -> None:
    encrypted = credential_encryption.encrypt(
        json.dumps({"access_key_id": "AKIALEGACY000000", "secret_access_key": "s" * 40})
    )
    account = SimpleNamespace(connection_method="legacy_keys", credentials_encrypted=encrypted)

    session = await build_aws_session(account)
    credentials = await session.get_credentials()

    assert credentials.access_key == "AKIALEGACY000000"


async def test_provider_uses_the_given_session() -> None:
    sentinel = object()
    provider = AWSProvider(session=sentinel, regions=["eu-west-3"])  # type: ignore[arg-type]
    assert provider.session is sentinel


def test_provider_needs_a_session_or_keys() -> None:
    with pytest.raises(ValueError):
        AWSProvider(regions=["eu-west-3"])


@pytest.mark.parametrize(
    "arn",
    [
        "arn:aws:iam::12345:role/x",
        "arn:aws:iam::123456789012:user/x",
        "arn:aws:iam::123456789012:role/",
        "not an arn",
    ],
)
def test_bad_role_arns_are_refused(arn: str) -> None:
    with pytest.raises(AWSRoleError):
        parse_role_arn(arn)


async def test_verify_refuses_a_role_landing_in_another_account() -> None:
    session = SimpleNamespace()
    sts = AsyncMock()
    sts.get_caller_identity.return_value = {"Account": "999999999999", "Arn": "x"}

    class Client:
        async def __aenter__(self):
            return sts

        async def __aexit__(self, *exc):
            return False

    session.client = lambda *a, **k: Client()
    target = RoleTarget(role_arn=ROLE_ARN, external_id="x" * 43, session_name="t")
    with patch("app.providers.aws_session.assumed_role_session", AsyncMock(return_value=session)):
        with pytest.raises(AWSRoleError):
            await verify_role(target)
