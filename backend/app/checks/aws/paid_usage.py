"""What compute really costs this account, read on its bill (Cost Explorer).

A list price overstates a saving as soon as a Savings Plan covers the usage,
and a commitment is owed whether the usage runs or not. Two facts settle it,
both measured on the last 14 billed days:

- the effective price of each usage type: what was paid, Savings Plan rate
  included, divided by the quantity billed;
- the usage still billed on demand. Usage that stops frees a part of the
  Savings Plan, which only saves money if it can cover some of that instead.
  When nothing is left on demand, stopping covered usage saves nothing.

AWS bills the customer 0.01 USD per request: two per scan, and only when a
control has a candidate to price.
"""

import asyncio
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from app.checks.aws.client import AWS_CONFIG, GLOBAL_REGION, AwsCaller
from app.checks.aws.pricing import HOURS_PER_MONTH
from app.checks.engine.base import CheckContext, CheckFailedError

WINDOW_DAYS = 14
WINDOW_HOURS = WINDOW_DAYS * 24
# Cost Explorer needs about a day to show a day completely.
BILLING_LAG_DAYS = 1
MAX_PAGES = 20
# Two controls count on the same on-demand usage (AWS-21 and AWS-22). Each may
# use half of it, so together they never promise the same dollar twice.
SHARE_PER_CONTROL = Decimal("0.5")

# "EUW3-Fargate-GB-Hours" -> "Fargate-GB-Hours". us-east-1 may have no prefix.
_REGION_PREFIX = re.compile(r"^[A-Z]{2,4}\d?-")
# What a Compute Savings Plan can cover.
_PLAN_ELIGIBLE = re.compile(r"^(BoxUsage|Fargate-(ARM-)?(vCPU|GB)-Hours|Lambda-GB-Second)")


@dataclass(frozen=True)
class PaidUsage:
    currency: str
    # (region, usage type without its region prefix) -> (cost, quantity)
    usage: dict[tuple[str, str], tuple[Decimal, Decimal]]
    # Eligible for a Savings Plan but billed on demand, per month.
    on_demand_monthly: Decimal
    start: date
    end: date

    def unit_price(self, region: str, usage_type: str) -> Decimal | None:
        """Average price paid per unit, or None when the bill shows no such usage."""
        cost, quantity = self.usage.get((region, usage_type), (Decimal(0), Decimal(0)))
        return cost / quantity if quantity > 0 and cost > 0 else None

    def monthly_quantity(self, region: str, usage_type: str) -> Decimal:
        _, quantity = self.usage.get((region, usage_type), (Decimal(0), Decimal(0)))
        return quantity / WINDOW_HOURS * HOURS_PER_MONTH

    def payable_share(self, stopped_usage: Iterable[Decimal]) -> Decimal:
        """Part of the usage to stop that really leaves the bill (0 to 1)."""
        total = sum(stopped_usage, Decimal(0))
        if total <= 0:
            return Decimal(0)
        return min(Decimal(1), self.on_demand_monthly * SHARE_PER_CONTROL / total)

    def evidence(self) -> dict[str, Any]:
        return {
            "source": "aws_cost_explorer",
            "billed_from": self.start.isoformat(),
            "billed_to": self.end.isoformat(),
            "on_demand_monthly": str(self.on_demand_monthly.quantize(Decimal("0.01"))),
        }


@dataclass
class _Shared:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    value: PaidUsage | None = None


async def paid_usage(context: CheckContext, aws: AwsCaller, session: Any) -> PaidUsage:
    """The bill of the account, read once per scan whatever the number of controls."""
    shared: _Shared = context.shared.setdefault("aws.paid_usage", _Shared())
    async with shared.lock:
        if shared.value is None:
            shared.value = await _read(context, aws, session)
        return shared.value


async def _read(context: CheckContext, aws: AwsCaller, session: Any) -> PaidUsage:
    end = datetime.now(timezone.utc).date() - timedelta(days=BILLING_LAG_DAYS)
    start = end - timedelta(days=WINDOW_DAYS)
    async with session.client("ce", region_name=GLOBAL_REGION, config=AWS_CONFIG) as ce:
        # Reserved instances are left out: they are owed for the whole term.
        paid, currency = await _by_usage(
            context, aws, ce, start, end, ["Usage", "SavingsPlanCoveredUsage"]
        )
        on_demand, _ = await _by_usage(context, aws, ce, start, end, ["Usage"])
    if not paid or currency is None:
        raise CheckFailedError(aws.control_id, "NoBillingData")
    eligible = sum(
        (cost for (_, kind), (cost, _) in on_demand.items() if _PLAN_ELIGIBLE.match(kind)),
        Decimal(0),
    )
    return PaidUsage(currency, paid, eligible / WINDOW_HOURS * HOURS_PER_MONTH, start, end)


async def _by_usage(
    context: CheckContext, aws: AwsCaller, ce: Any, start: date, end: date, records: list[str]
) -> tuple[dict[tuple[str, str], tuple[Decimal, Decimal]], str | None]:
    request: dict[str, Any] = {
        "TimePeriod": {"Start": start.isoformat(), "End": end.isoformat()},
        "Granularity": "MONTHLY",
        # Amortized: usage under a Savings Plan is priced at the plan's rate.
        "Metrics": ["AmortizedCost", "UsageQuantity"],
        "GroupBy": [
            {"Type": "DIMENSION", "Key": "REGION"},
            {"Type": "DIMENSION", "Key": "USAGE_TYPE"},
        ],
        "Filter": {
            "And": [
                {"Dimensions": {"Key": "RECORD_TYPE", "Values": records}},
                # A management account sees its whole organization.
                {
                    "Dimensions": {
                        "Key": "LINKED_ACCOUNT",
                        "Values": [context.account_identifier],
                    }
                },
            ]
        },
    }
    totals: dict[tuple[str, str], list[Decimal]] = defaultdict(lambda: [Decimal(0), Decimal(0)])
    currency: str | None = None
    for _ in range(MAX_PAGES):
        page = await aws.require(ce, "get_cost_and_usage", **request)
        for period in page.get("ResultsByTime", []):
            for group in period.get("Groups", []):
                region, usage_type = group["Keys"]
                cost = group["Metrics"]["AmortizedCost"]
                currency = str(cost["Unit"])
                total = totals[(region, _REGION_PREFIX.sub("", usage_type))]
                total[0] += Decimal(cost["Amount"])
                total[1] += Decimal(group["Metrics"]["UsageQuantity"]["Amount"])
        if not page.get("NextPageToken"):
            return {key: (total[0], total[1]) for key, total in totals.items()}, currency
        request["NextPageToken"] = page["NextPageToken"]
    raise CheckFailedError(aws.control_id, "TooManyPages", "get_cost_and_usage")
