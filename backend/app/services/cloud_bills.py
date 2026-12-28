"""Monthly cloud bill of an account, from Cost Explorer or Azure Cost Management.

AWS bills the customer 0.01 USD for each Cost Explorer request, so a bill read
successfully is kept for a day. A bill that cannot be read is unknown, never
estimated: the health score is then marked partial.
"""

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.aws.client import AWS_CONFIG, GLOBAL_REGION, AwsCaller
from app.checks.azure.client import AzureCaller, AzureSession
from app.checks.azure.pricing import read_total
from app.checks.engine.base import CheckFailedError
from app.core.tenancy import scoped
from app.domain.findings_service import utcnow
from app.domain.money import Money
from app.models.cloud_account import CloudAccount
from app.models.cloud_bill import CloudBill

logger = structlog.get_logger(__name__)

BILL_MAX_AGE = timedelta(hours=24)
METRIC = "UnblendedCost"
# Savings are computed on list prices before tax: compare like with like.
EXCLUDED_RECORD_TYPES = ["Tax", "Credit", "Refund"]


def last_closed_month(today: date) -> date:
    """First day of the last finished calendar month."""
    return (today.replace(day=1) - timedelta(days=1)).replace(day=1)


async def read_aws_bill(session: Any, account_identifier: str, month: date) -> Money | None:
    """Bill of ``month``, or None when AWS does not give a usable amount."""
    end = (month + timedelta(days=32)).replace(day=1)
    try:
        async with session.client("ce", region_name=GLOBAL_REGION, config=AWS_CONFIG) as client:
            response = await AwsCaller("cloud-bill").require(
                client,
                "get_cost_and_usage",
                TimePeriod={"Start": month.isoformat(), "End": end.isoformat()},
                Granularity="MONTHLY",
                Metrics=[METRIC],
                Filter={
                    "And": [
                        # A management account sees its whole organization.
                        {"Dimensions": {"Key": "LINKED_ACCOUNT", "Values": [account_identifier]}},
                        {
                            "Not": {
                                "Dimensions": {
                                    "Key": "RECORD_TYPE",
                                    "Values": EXCLUDED_RECORD_TYPES,
                                }
                            }
                        },
                    ]
                },
            )
        total = response["ResultsByTime"][0]["Total"][METRIC]
        bill = Money(Decimal(total["Amount"]), total["Unit"])
    except CheckFailedError as exc:
        logger.warning("cloud_bill.unavailable", error=exc.code)
        return None
    except (KeyError, IndexError, ValueError, InvalidOperation) as exc:
        logger.warning("cloud_bill.unreadable", error=type(exc).__name__)
        return None
    return bill if bill.amount > 0 else None


async def read_azure_bill(session: AzureSession, month: date) -> Money | None:
    """Bill of ``month``, or None when Azure does not give a usable amount.

    Usage and purchases of the subscription, before tax and credits. The whole
    subscription, even when the scan is limited to some resource groups. Zero is
    a usable amount: a new subscription must not hide the bills of the others.
    """
    end = (month + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    try:
        bill = await read_total(AzureCaller("cloud-bill", session), month, end)
    except CheckFailedError as exc:
        logger.warning("cloud_bill.unavailable", error=exc.code)
        return None
    return bill if bill is not None and bill.amount >= 0 else None


async def refresh_bill(
    db: AsyncSession, account: CloudAccount, session: Any, now: datetime | None = None
) -> CloudBill | None:
    """Bill of the last closed month, read at most once a day. Flushes."""
    current = now or utcnow()
    month = last_closed_month(current.date())
    result = await db.execute(
        select(CloudBill).where(
            CloudBill.cloud_account_id == account.id,
            CloudBill.organization_id == account.organization_id,
            CloudBill.month == month,
        )
    )
    stored = result.scalar_one_or_none()
    if stored is not None and current - stored.fetched_at < BILL_MAX_AGE:
        return stored

    if account.provider == "azure":
        bill = await read_azure_bill(session, month)
    else:
        bill = await read_aws_bill(session, account.account_identifier, month)
    if bill is None:
        return stored
    if stored is None:
        stored = CloudBill(
            id=uuid.uuid4(),
            organization_id=account.organization_id,
            cloud_account_id=account.id,
            month=month,
        )
        db.add(stored)
    stored.amount = bill.amount
    stored.currency = bill.currency
    stored.fetched_at = current
    await db.flush()
    return stored


async def latest_bill(
    db: AsyncSession, organization_id: uuid.UUID, cloud_account_id: uuid.UUID
) -> CloudBill | None:
    """The most recent monthly bill stored for one account of the organization."""
    result = await db.execute(
        scoped(select(CloudBill), CloudBill, organization_id)
        .where(CloudBill.cloud_account_id == cloud_account_id)
        .order_by(CloudBill.month.desc())
        .limit(1)
    )
    return result.scalar_one_or_none()
