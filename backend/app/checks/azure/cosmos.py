"""AZ-28 - Cosmos DB container with far more throughput than it uses.

Default severity low: it costs money, it opens no hole.

Only manual throughput set on a container of the SQL API, which is billed by
the hour whatever its use. Autoscale and serverless follow the use already.
Shared throughput and the other APIs are not looked at.
"""

import math
from decimal import Decimal
from typing import Any

from app.checks.azure import fix_guidance as guidance
from app.checks.azure.common import AzureCheck, properties, resource_ref
from app.checks.azure.finops import OVERSIZED_COSMOS
from app.checks.azure.usage import measured
from app.checks.engine.base import CheckContext, CheckFailedError, FindingDraft
from app.domain.money import Money

API_VERSION = "2024-05-15"
MIN_THROUGHPUT = 400  # the lowest Azure accepts on a container
STEP = 100
# The highest use of the last 30 days must stay under this share of the new size.
TARGET_USE = 0.7
METRIC = "NormalizedRUConsumption"
OTHER_MODES = {"EnableServerless", "EnableTable", "EnableCassandra", "EnableGremlin"}


def smaller_throughput(current: int, peak_percent: float, minimum: int) -> int | None:
    """New throughput, or None when at least half of it cannot be saved."""
    needed = current * peak_percent / 100 / TARGET_USE
    size = max(math.ceil(needed / STEP) * STEP, minimum, MIN_THROUGHPUT)
    return size if size * 2 <= current else None


def _name(value: str) -> str:
    return value.replace("'", "''")


class OversizedCosmosContainer(AzureCheck):
    spec = OVERSIZED_COSMOS
    required_actions = (
        "Microsoft.DocumentDB/databaseAccounts/read",
        "Microsoft.DocumentDB/databaseAccounts/sqlDatabases/read",
        "Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers/read",
        "Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers/throughputSettings/read",
        "Microsoft.Insights/metrics/read",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        azure, found = self.caller(context), []
        failure: CheckFailedError | None = None
        for account in await self.inventory(context).resources(azure, "cosmos_accounts"):
            if not self._billed_by_throughput(account):
                continue
            try:
                databases = await azure.require_list(f"{account['id']}/sqlDatabases", API_VERSION)
                for database in databases:
                    path = f"{database['id']}/containers"
                    for container in await azure.require_list(path, API_VERSION):
                        draft = await self._inspect(context, account, database, container)
                        if draft is not None:
                            found.append(draft)
            except CheckFailedError as exc:
                failure = failure or exc
        if failure is not None:
            raise CheckFailedError(self.spec.id, failure.code, failure.detail, partial=found)
        return found

    @staticmethod
    def _billed_by_throughput(account: dict[str, Any]) -> bool:
        values = properties(account)
        modes = {str(mode.get("name")) for mode in values.get("capabilities") or []}
        return (
            account.get("kind", "GlobalDocumentDB") == "GlobalDocumentDB"
            and not modes & OTHER_MODES
            # The free tier hides a part of the price, writes in several regions double it.
            and not values.get("enableFreeTier")
            and not values.get("enableMultipleWriteLocations")
        )

    async def _inspect(
        self,
        context: CheckContext,
        account: dict[str, Any],
        database: dict[str, Any],
        container: dict[str, Any],
    ) -> FindingDraft | None:
        azure = self.caller(context)
        settings = await azure.get(
            f"{container['id']}/throughputSettings/default", API_VERSION, absent=("NotFound",)
        )
        throughput = properties(settings or {}).get("resource") or {}
        current = int(throughput.get("throughput") or 0)
        if throughput.get("autoscaleSettings") or current < 2 * MIN_THROUGHPUT:
            return None
        database_name, name = str(database["name"]), str(container["name"])
        usage = await measured(
            azure,
            account["id"],
            {METRIC: "maximum"},
            where=f"DatabaseName eq '{_name(database_name)}' "
            f"and CollectionName eq '{_name(name)}'",
        )
        if not usage.watched(METRIC, "maximum"):
            return None
        peak = usage.peak(METRIC)
        new = smaller_throughput(current, peak, int(throughput.get("minimumThroughput") or 0))
        if new is None:
            return None

        regions = [
            str(place.get("locationName", "")).replace(" ", "").lower()
            for place in properties(account).get("locations") or []
        ]
        unit = await self.costs(context).cosmos_month(regions or [str(account["location"])])
        cost = Money(unit.money.amount * current / STEP, unit.money.currency).rounded()
        saving = Money(unit.money.amount * (current - new) / STEP, unit.money.currency).rounded()
        item = {**container, "location": account.get("location"), "tags": account.get("tags")}
        return FindingDraft(
            resource=resource_ref(item, "cosmos_container"),
            monthly_cost=cost,
            monthly_saving=saving if unit.known else Money(Decimal(0), saving.currency),
            evidence={
                "throughput": current,
                "recommended_throughput": new,
                "peak_use_percent": peak,
                "regions": len(regions) or 1,
                "cost": unit.basis,
            },
            fix_guidance=guidance.oversized_cosmos(
                container,
                str(account["name"]),
                database_name,
                context.account_identifier,
                current,
                new,
                peak,
            ),
        )
