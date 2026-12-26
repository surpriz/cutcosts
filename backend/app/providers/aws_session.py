"""Build the aioboto3 session used to scan a customer AWS account.

Two ways in:
- ``role`` (V0-04): CutCosts' own identity assumes the customer role with the
  account's ExternalId. Nothing secret about the customer is stored; the
  temporary credentials live in memory only and refresh themselves, so a scan
  longer than the session duration keeps working.
- ``legacy_keys``: accounts connected before V0-04 keep their encrypted keys
  until they are migrated. No new account can use this path.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import aioboto3
from aiobotocore.credentials import AioRefreshableCredentials  # type: ignore[import-untyped]
from aiobotocore.session import get_session  # type: ignore[import-untyped]
from botocore.exceptions import ClientError

from app.core.config import settings
from app.core.security import credential_encryption
from app.domain.enums import ConnectionMethod

ROLE_ARN_PATTERN = re.compile(r"^arn:aws:iam::(\d{12}):role/[A-Za-z0-9+=,.@_/-]{1,512}$")
ROLE_SESSION_DURATION_SECONDS = 3600
STS_REGION = "us-east-1"


class AWSRoleError(Exception):
    """CutCosts could not assume the customer role."""


@dataclass(frozen=True)
class RoleTarget:
    """Everything needed to assume a customer role. Holds no secret."""

    role_arn: str
    external_id: str
    session_name: str

    @property
    def account_id(self) -> str:
        match = ROLE_ARN_PATTERN.match(self.role_arn)
        if match is None:
            raise AWSRoleError("Invalid role ARN")
        return match.group(1)


def parse_role_arn(role_arn: str) -> str:
    """Return the 12-digit account id of a role ARN, or raise ``AWSRoleError``."""
    match = ROLE_ARN_PATTERN.match(role_arn.strip())
    if match is None:
        raise AWSRoleError("The role ARN must look like arn:aws:iam::123456789012:role/Name")
    return match.group(1)


def _base_session() -> aioboto3.Session:
    """CutCosts' own identity, from the standard AWS credential chain."""
    return aioboto3.Session()


async def _assume(target: RoleTarget) -> dict[str, Any]:
    async with _base_session().client("sts", region_name=STS_REGION) as sts:
        try:
            response = await sts.assume_role(
                RoleArn=target.role_arn,
                RoleSessionName=target.session_name,
                ExternalId=target.external_id,
                DurationSeconds=ROLE_SESSION_DURATION_SECONDS,
            )
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "Unknown")
            raise AWSRoleError(f"AssumeRole refused ({code})") from exc
    credentials = response["Credentials"]
    return {
        "access_key": credentials["AccessKeyId"],
        "secret_key": credentials["SecretAccessKey"],
        "token": credentials["SessionToken"],
        "expiry_time": credentials["Expiration"].isoformat(),
    }


async def assumed_role_session(target: RoleTarget) -> aioboto3.Session:
    """A session on the customer account whose credentials refresh on expiry."""

    async def refresh() -> dict[str, Any]:
        return await _assume(target)

    credentials = AioRefreshableCredentials.create_from_metadata(
        metadata=await refresh(),
        refresh_using=refresh,
        method="sts-assume-role",
    )
    botocore_session = get_session()
    botocore_session._credentials = credentials  # noqa: SLF001 - documented aiobotocore pattern
    return aioboto3.Session(botocore_session=botocore_session)


def role_target_for(account: Any) -> RoleTarget:
    if not account.role_arn or not account.external_id:
        raise AWSRoleError("This account has no role configured yet")
    return RoleTarget(
        role_arn=account.role_arn,
        external_id=account.external_id,
        session_name=f"cutcosts-{str(account.id)[:8]}",
    )


async def build_aws_session(account: Any) -> aioboto3.Session:
    """Session for a stored ``CloudAccount``, whatever its connection method."""
    if account.connection_method == ConnectionMethod.ROLE.value:
        return await assumed_role_session(role_target_for(account))

    if not account.credentials_encrypted:
        raise AWSRoleError("This account has no usable connection")
    credentials = json.loads(credential_encryption.decrypt(account.credentials_encrypted))
    return aioboto3.Session(
        aws_access_key_id=credentials["access_key_id"],
        aws_secret_access_key=credentials["secret_access_key"],
    )


async def verify_role(target: RoleTarget) -> dict[str, str]:
    """Assume the role and check it lands in the expected account."""
    session = await assumed_role_session(target)
    async with session.client("sts", region_name=STS_REGION) as sts:
        identity = await sts.get_caller_identity()
    if identity["Account"] != target.account_id:
        raise AWSRoleError("The role belongs to another AWS account")
    return {"account_id": identity["Account"], "arn": identity["Arn"]}


def quick_create_url(external_id: str, role_name: str | None = None) -> str | None:
    """One-click CloudFormation link, or None when the template is not published."""
    from urllib.parse import quote

    if not settings.AWS_ROLE_TEMPLATE_URL or not settings.CUTCOSTS_AWS_PRINCIPAL_ARN:
        return None
    region = settings.AWS_ROLE_LAUNCH_REGION
    params = {
        "templateURL": settings.AWS_ROLE_TEMPLATE_URL,
        "stackName": settings.AWS_ROLE_STACK_NAME,
        "param_ExternalId": external_id,
        "param_CutCostsPrincipalArn": settings.CUTCOSTS_AWS_PRINCIPAL_ARN,
        "param_RoleName": role_name or settings.AWS_ROLE_DEFAULT_NAME,
    }
    query = "&".join(f"{key}={quote(value, safe='')}" for key, value in params.items())
    return (
        f"https://{region}.console.aws.amazon.com/cloudformation/home"
        f"?region={region}#/stacks/quickcreate?{query}"
    )


def stack_console_url() -> str:
    """The customer's CutCosts stack in the CloudFormation console.

    AWS documents no link that pre-fills an update, so this one only finds the
    stack: the customer pastes the template URL in the update form.
    """
    from urllib.parse import quote

    region = settings.AWS_ROLE_LAUNCH_REGION
    return (
        f"https://{region}.console.aws.amazon.com/cloudformation/home"
        f"?region={region}#/stacks?filteringText={quote(settings.AWS_ROLE_STACK_NAME, safe='')}"
    )
