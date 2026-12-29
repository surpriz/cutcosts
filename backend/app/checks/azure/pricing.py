"""Monthly cost of an Azure resource: what was billed, else the list price.

1. What Azure billed for the resource over the last 30 days (Cost Management),
   read in one query per scan, in the billing currency.
2. Otherwise, the public price of the region (Azure Retail Prices, no sign-in,
   nothing about the customer in the request), in USD.

Never a guess: with neither, the cost is reported as unavailable (amount 0 and
the reason). ``evidence["cost"]`` always says which of the three it is. A cost
that cannot be read never makes a control fail.
"""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.checks.azure.client import AzureCaller, retry_delay
from app.checks.engine.base import CheckFailedError
from app.domain.money import DEFAULT_DISPLAY_CURRENCY, Money

COST_API_VERSION = "2023-11-01"
RETAIL_URL = "https://prices.azure.com/api/retail/prices"
RETAIL_CURRENCY = "USD"
HOURS_PER_MONTH = Decimal("730")
BILLED_DAYS = 30
RETAIL_RETRIES = 3
_AMOUNT_COLUMNS = ("Cost", "PreTaxCost")


@dataclass(frozen=True)
class CostEstimate:
    """A monthly cost and how it was obtained, for ``Finding.evidence``."""

    money: Money
    basis: dict[str, Any]

    @property
    def known(self) -> bool:
        return self.basis["status"] in ("billed", "estimated")


def not_billed(currency: str, reason: str) -> CostEstimate:
    """The resource itself costs nothing (network rule, role, DNS record)."""
    return CostEstimate(Money.zero(currency), {"status": "not_billed", "reason": reason})


def unavailable(currency: str, reason: str) -> CostEstimate:
    return CostEstimate(Money.zero(currency), {"status": "unavailable", "reason": reason})


async def _query_cost(
    azure: AzureCaller, first: date, last: date, grouping: list[str]
) -> dict[str, Any]:
    """Cost of the subscription between two days, both included."""
    body = {
        "type": "ActualCost",
        "timeframe": "Custom",
        "timePeriod": {"from": f"{first}T00:00:00Z", "to": f"{last}T23:59:59Z"},
        "dataset": {
            "granularity": "None",
            "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
            "grouping": [{"type": "Dimension", "name": name} for name in grouping],
        },
    }
    path = f"{azure.session.scope}/providers/Microsoft.CostManagement/query"
    return await azure.query(path, COST_API_VERSION, body)


def _column(names: list[str], *wanted: str) -> int:
    return next(names.index(name) for name in wanted if name in names)


async def read_total(azure: AzureCaller, first: date, last: date) -> Money | None:
    """Total cost of the subscription, or None when it cannot be read.

    Azure answers without any row when nothing was billed: that is a known zero.
    """
    answer = await _query_cost(azure, first, last, [])
    names = [str(column.get("name")) for column in answer.get("columns") or []]
    try:
        amount, currency = _column(names, *_AMOUNT_COLUMNS), _column(names, "Currency")
        rows = [Money(Decimal(str(r[amount])), str(r[currency])) for r in answer["rows"]]
    except (StopIteration, InvalidOperation, ValueError, IndexError):
        return None
    if not rows:
        return Money.zero(DEFAULT_DISPLAY_CURRENCY)  # zero in every currency
    # Several currencies: no single amount is the bill.
    return rows[0] if len(rows) == 1 else None


def _escape(value: str) -> str:
    return value.replace("'", "''")


@dataclass
class CostBook:
    """Costs of one scan, shared by every control through ``context.shared``."""

    currency: str
    transport: httpx.AsyncBaseTransport | None = None
    _billed: dict[str, Money] | None = None
    _bill_error: str | None = None
    _prices: dict[str, list[dict[str, Any]] | None] = field(default_factory=dict)

    # --- what Azure billed ---------------------------------------------------

    async def _load_bill(self, azure: AzureCaller) -> dict[str, Money]:
        if self._billed is not None:
            return self._billed
        self._billed = {}
        end = datetime.now(UTC).date()
        try:
            answer = await _query_cost(
                azure, end - timedelta(days=BILLED_DAYS), end - timedelta(days=1), ["ResourceId"]
            )
            self._billed = self._read_rows(answer)
        except CheckFailedError as exc:
            self._bill_error = exc.code
        except (StopIteration, InvalidOperation, ValueError, IndexError):
            self._bill_error = "UnreadableBill"
        return self._billed

    @staticmethod
    def _read_rows(answer: dict[str, Any]) -> dict[str, Money]:
        names = [str(column.get("name")) for column in answer.get("columns") or []]
        if not names:
            return {}
        amount = _column(names, *_AMOUNT_COLUMNS)
        resource, currency = _column(names, "ResourceId"), _column(names, "Currency")
        billed: dict[str, Money] = {}
        mixed: set[str] = set()
        for row in answer["rows"]:
            key = str(row[resource]).lower()
            money = Money(Decimal(str(row[amount])), str(row[currency]))
            if key in billed and billed[key].currency != money.currency:
                mixed.add(key)
            else:
                billed[key] = billed[key] + money if key in billed else money
        return {key: money for key, money in billed.items() if key and key not in mixed}

    async def billing_currency(self, azure: AzureCaller) -> str | None:
        """Currency Azure bills the subscription in, None when the bill cannot tell.

        Read from the same query as the costs: no extra call.
        """
        currencies = {money.currency for money in (await self._load_bill(azure)).values()}
        return currencies.pop() if len(currencies) == 1 else None

    async def billed(self, azure: AzureCaller, resource_id: str) -> CostEstimate:
        """What the resource was billed over the last 30 days."""
        money = (await self._load_bill(azure)).get(resource_id.lower())
        if money is None:
            reason = f"bill not readable ({self._bill_error})" if self._bill_error else "not billed"
            return unavailable(self.currency, f"{reason} over the last {BILLED_DAYS} days")
        return CostEstimate(
            money.rounded(),
            {"status": "billed", "method": "azure_cost_management", "days": BILLED_DAYS},
        )

    # --- public list prices --------------------------------------------------

    async def _retail(self, query: str) -> list[dict[str, Any]] | None:
        """Pay-as-you-go prices matching ``query``, None when Azure does not answer."""
        if query not in self._prices:
            self._prices[query] = await self._fetch(f"{query} and priceType eq 'Consumption'")
        return self._prices[query]

    async def _fetch(self, query: str) -> list[dict[str, Any]] | None:
        try:
            async with httpx.AsyncClient(timeout=30, transport=self.transport) as client:
                for attempt in range(RETAIL_RETRIES + 1):
                    response = await client.get(RETAIL_URL, params={"$filter": query})
                    if response.status_code != 429 or attempt == RETAIL_RETRIES:
                        break
                    await asyncio.sleep(min(retry_delay(response, attempt), 30))
                response.raise_for_status()
                items = response.json().get("Items") or []
        except (httpx.HTTPError, ValueError, AttributeError):
            return None
        return [i for i in items if not Decimal(str(i.get("tierMinimumUnits") or 0))]

    async def _one_price(self, query: str, keep: Any = None) -> tuple[Decimal | None, str]:
        """The single price of ``query``. Several different prices prove nothing."""
        items = await self._retail(query)
        if items is None:
            return None, "price list not reachable"
        prices = {Decimal(str(i["retailPrice"])) for i in items if keep is None or keep(i)}
        if len(prices) != 1:
            return None, "no price found" if not prices else "several prices match"
        return prices.pop(), ""

    @staticmethod
    def _estimate(price: Decimal | None, quantity: Decimal, reason: str) -> CostEstimate:
        if price is None:
            return unavailable(RETAIL_CURRENCY, reason)
        return CostEstimate(
            Money(price * quantity, RETAIL_CURRENCY).rounded(),
            {
                "status": "estimated",
                "method": "azure_retail_price",
                "unit_price_usd": str(price),
                "quantity": str(quantity),
            },
        )

    async def vm_month(self, region: str, size: str, windows: bool) -> CostEstimate:
        price, reason = await self._one_price(
            f"serviceName eq 'Virtual Machines' and armRegionName eq '{_escape(region)}' "
            f"and armSkuName eq '{_escape(size)}'",
            lambda i: str(i["productName"]).endswith(" Windows") is windows
            and not str(i["skuName"]).endswith((" Spot", " Low Priority"))
            and "Cloud Services" not in str(i["productName"]),
        )
        return self._estimate(price, HOURS_PER_MONTH, reason)

    async def disk_month(self, region: str, disk: dict[str, Any]) -> CostEstimate:
        sku = str((disk.get("sku") or {}).get("name") or "")
        properties = disk.get("properties") or {}
        kind, _, redundancy = sku.partition("_")
        tier = str(properties.get("tier") or "") or disk_tier(kind, properties.get("diskSizeGB"))
        product = {
            "Premium": "Premium SSD Managed Disks",
            "StandardSSD": "Standard SSD Managed Disks",
            "Standard": "Standard HDD Managed Disks",
        }.get(kind)
        if not product or not tier:
            return unavailable(RETAIL_CURRENCY, f"no simple list price for {sku or 'this disk'}")
        price, reason = await self._one_price(
            f"serviceName eq 'Storage' and armRegionName eq '{_escape(region)}' "
            f"and productName eq '{product}' "
            f"and meterName eq '{_escape(tier)} {_escape(redundancy)} Disk'"
        )
        return self._estimate(price, Decimal(1), reason)

    async def public_ip_month(self, region: str, sku: str, allocation: str) -> CostEstimate:
        meter = f"{sku} IPv4 {allocation} Public IP"
        price, reason = await self._one_price(
            f"serviceName eq 'Virtual Network' and armRegionName eq '{_escape(region)}' "
            f"and productName eq 'IP Addresses' and meterName eq '{_escape(meter)}'"
        )
        return self._estimate(price, HOURS_PER_MONTH, reason)

    async def cosmos_month(self, regions: list[str]) -> CostEstimate:
        """100 RU/s of manual throughput, written once and copied to every region."""
        total = Decimal(0)
        for region in regions:
            price, reason = await self._one_price(
                f"serviceName eq 'Azure Cosmos DB' and armRegionName eq '{_escape(region)}' "
                "and productName eq 'Azure Cosmos DB' and skuName eq 'RUs' "
                "and meterName eq '100 RU/s'"
            )
            if price is None:
                return unavailable(RETAIL_CURRENCY, reason)
            total += price
        # Not rounded: multiplied by the throughput afterwards.
        return CostEstimate(
            Money(total * HOURS_PER_MONTH, RETAIL_CURRENCY),
            {
                "status": "estimated",
                "method": "azure_retail_price",
                "unit_price_usd": str(total),
                "quantity": str(HOURS_PER_MONTH),
            },
        )


# Managed disks are billed by tier, the first one large enough for the disk.
_TIER_SIZES = (
    (4, 1),
    (8, 2),
    (16, 3),
    (32, 4),
    (64, 6),
    (128, 10),
    (256, 15),
    (512, 20),
    (1024, 30),
    (2048, 40),
    (4096, 50),
    (8192, 60),
    (16384, 70),
    (32767, 80),
)
_TIER_LETTERS = {"Premium": "P", "StandardSSD": "E", "Standard": "S"}


def disk_tier(kind: str, size_gb: Any) -> str | None:
    letter = _TIER_LETTERS.get(kind)
    if letter is None or not isinstance(size_gb, int) or size_gb <= 0:
        return None
    for limit, number in _TIER_SIZES:
        # Standard HDD starts at S4 (32 GB).
        if size_gb <= limit and not (letter == "S" and number < 4):
            return f"{letter}{number}"
    return None
