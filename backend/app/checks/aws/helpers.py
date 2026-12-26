"""Helpers of the IAM, logging, encryption and secret controls (AWS-06 to AWS-12)."""

import asyncio
import csv
import io
import shlex
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from app.checks.aws.client import AWS_CONFIG, GLOBAL_REGION, AwsCaller, Sleeper
from app.checks.engine.base import CheckContext, CheckFailedError
from app.domain.money import Money

Clock = Callable[[], datetime]

ROOT_USER = "<root_account>"
_REPORT_ATTEMPTS = 10
_REPORT_DELAY_SECONDS = 2.0


def utcnow() -> datetime:
    """Naive UTC, same convention as the stored timestamps."""
    return datetime.now(UTC).replace(tzinfo=None)


def zero(context: CheckContext) -> Money:
    """Explicit zero for a pure risk, in the billing currency of the account."""
    return Money.zero(context.billing_currency)


def q(value: str) -> str:
    """Quote a value taken from the customer account before putting it in a CLI.

    Names come from customer data (rule 7.11): a crafted name must not turn
    the suggested command into another one.
    """
    return shlex.quote(value)


def parse_aws_datetime(value: Any) -> datetime | None:
    """Datetime from boto3 or from the credential report, as naive UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text or text in {"N/A", "no_information", "not_supported"}:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def is_true(value: str | None) -> bool:
    return (value or "").strip().lower() == "true"


async def fetch_credential_report(
    control_id: str, session: Any, sleep: Sleeper = asyncio.sleep
) -> list[dict[str, str]]:
    """Rows of the IAM credential report (one per user, plus the root account).

    The report holds metadata only: dates, MFA and key status, never a
    password or a key secret. ``GenerateCredentialReport`` only builds this
    read-only report (AWS keeps it four hours).
    """
    aws = AwsCaller(control_id, sleep)
    async with session.client("iam", region_name=GLOBAL_REGION, config=AWS_CONFIG) as iam:
        for _ in range(_REPORT_ATTEMPTS):
            state = (await aws.require(iam, "generate_credential_report")).get("State")
            if state == "COMPLETE":
                break
            await sleep(_REPORT_DELAY_SECONDS)
        else:
            raise CheckFailedError(control_id, "ReportNotReady", "generate_credential_report")
        response = await aws.require(iam, "get_credential_report")

    content = response.get("Content", b"")
    text = content.decode("utf-8") if isinstance(content, bytes) else str(content)
    return list(csv.DictReader(io.StringIO(text)))
