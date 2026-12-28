"""AZ-20 - Steady usage paid at the pay-as-you-go price.

Default severity low: it costs money, it opens no hole.

The amounts are Azure's own recommendations (Azure Advisor), never an estimate
of ours: Azure sees the hourly usage and the reservations already bought. Only
one-year offers are kept, the most cautious ones. Advisor can publish the same
offer for several look-back periods: only the longest is kept, so that a saving
is never counted twice.

Microsoft does not document the fields of a cost recommendation. Only the
explicit yearly amount (``annualSavingsAmount``) is used. If it is missing, the
control fails instead of guessing a unit.
"""

from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import Any

from app.checks.azure.common import AzureCheck, iac, one_line, properties
from app.checks.azure.finops import MISSING_RESERVATION
from app.checks.azure.inventory import NOT_REGISTERED
from app.checks.engine.base import CheckContext, CheckFailedError, FindingDraft, ResourceRef
from app.domain.enums import DowntimeRisk
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

ONE_YEAR = ("P1Y", "")
# Advisor recommendation type -> what is reserved. From the public reference
# "Cost recommendations" of Azure Advisor (2026-09-25). The savings plan is left
# out: it covers the same machines as a reservation.
RESERVATIONS = {
    "84b1a508-fc21-49da-979e-96894f1665df": "virtual machines",
    "885cd4f5-dfa0-4d68-bbfd-00f89fc2b69c": "SQL databases",
    "06ad499a-0952-48d3-b061-ec81c9cabb8b": "PostgreSQL",
    "a8fd63ce-4600-43eb-af33-a6d5481f5930": "MySQL",
    "a205074f-8049-48b3-903f-556f5e530ae3": "Cosmos DB",
    "8ee30d6b-2c73-452a-b4ad-e4386cd6f7d0": "Azure Cache for Redis",
    "5b8ddf04-be28-44ec-ab2c-a63a34d1de13": "App Service",
    "0eb54047-acd9-4f26-8ffb-8cec713782d6": "managed disks",
    "407b6ad6-8e0b-40e7-9384-643520cae0ed": "Azure Files",
    "0169a2e1-c7bf-4c37-90b8-0714811c82d3": "blob storage",
    "680a5388-28aa-44e8-88af-32e3598dc869": "Synapse Analytics",
}


def _text(details: dict[str, Any], *names: str) -> str:
    return next((str(details[name]) for name in names if details.get(name)), "")


class MissingReservation(AzureCheck):
    spec = MISSING_RESERVATION
    required_actions = ("Microsoft.Advisor/recommendations/read",)

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        azure = self.caller(context)
        items = await azure.list_all(
            f"{azure.session.scope}/providers/Microsoft.Advisor/recommendations",
            "2023-01-01",
            absent=NOT_REGISTERED,
            **{"$filter": "Category eq 'Cost'"},
        )
        return [
            self._draft(context, service, details) for service, details in self._offers(items or [])
        ]

    @staticmethod
    def _offers(items: Iterable[dict[str, Any]]) -> list[tuple[str, dict[str, Any]]]:
        """One offer per service, size and region."""
        best: dict[tuple[str, str, str], tuple[int, dict[str, Any]]] = {}
        for item in items:
            values = properties(item)
            service = RESERVATIONS.get(str(values.get("recommendationTypeId")).lower())
            details = values.get("extendedProperties") or {}
            if service is None or _text(details, "term") not in ONE_YEAR:
                continue
            key = (service, _text(details, "displaySKU", "sku", "vmSize"), _text(details, "region"))
            days = _text(details, "lookbackPeriod")
            period = int(days) if days.isdigit() else 0
            if key not in best or period > best[key][0]:
                best[key] = (period, details)
        return [(key[0], details) for key, (_period, details) in sorted(best.items())]

    def _yearly(self, details: dict[str, Any]) -> Decimal:
        try:
            amount = Decimal(str(details["annualSavingsAmount"]))
        except (KeyError, InvalidOperation) as exc:
            raise CheckFailedError(self.spec.id, "UnreadableAmount") from exc
        if not amount.is_finite() or amount < 0:
            raise CheckFailedError(self.spec.id, "UnreadableAmount")
        return amount

    def _draft(self, context: CheckContext, service: str, details: dict[str, Any]) -> FindingDraft:
        currency = _text(details, "savingsCurrency") or context.billing_currency
        saving = Money(self._yearly(details) / 12, currency).rounded()
        size = _text(details, "displaySKU", "sku", "vmSize")
        region, quantity = _text(details, "region"), _text(details, "displayQty", "qty")
        what = " ".join(part for part in (quantity and f"{quantity} x", size) if part) or service
        slug = "/".join(p.replace(" ", "-").lower() for p in (service, size, region) if p)
        return FindingDraft(
            resource=ResourceRef(
                resource_id=f"/subscriptions/{context.account_identifier}/reservation/{slug}",
                resource_type="reservation_offer",
                region=region or None,
                name=f"{service}: {what}",
            ),
            # Advisor gives the saving, not the current spend: shown as unknown.
            monthly_cost=Money.zero(currency),
            monthly_saving=saving,
            evidence={
                "source": "azure_advisor",
                "service": service,
                "size": size or None,
                "quantity": quantity or None,
                "term": "1 year",
                "lookback_days": _text(details, "lookbackPeriod") or None,
                "yearly_saving": str(details["annualSavingsAmount"]),
                "cost": {"status": "unavailable", "reason": "Advisor gives the saving only"},
            },
            fix_guidance=FixGuidance(
                summary_en=f"Reserve {what} ({service}) for one year.",
                summary_fr=f"Réserver {what} ({service}) pour un an.",
                why_en=(
                    "This usage has been steady and is paid at the full price. Azure gives a "
                    "discount in exchange for a one-year commitment, payable monthly."
                ),
                why_fr=(
                    "Cet usage est stable et payé au prix fort. Azure accorde une remise en "
                    "échange d'un engagement d'un an, payable au mois."
                ),
                cli=(
                    "az advisor recommendation list --category Cost "
                    f"--subscription {context.account_identifier} --output table"
                ),
                iac=iac(
                    "# A reservation is a purchase, not a resource to deploy. Buy it in the "
                    f"portal: Reservations > Add > {one_line(service)}",
                    "// A reservation is a purchase, not a resource to deploy. Buy it in the "
                    f"portal: Reservations > Add > {one_line(service)}",
                ),
                downtime_risk=DowntimeRisk.NONE,
                reversible=False,
                prerequisites=[
                    "Delete or resize unused resources first: a reservation is billed even if "
                    "usage drops.",
                    "Check that this usage will last at least 12 months (no migration planned).",
                    "The command shows Azure's recommendation. The purchase itself is made in the "
                    "portal: https://portal.azure.com/#view/Microsoft_Azure_Reservations",
                ],
                docs_url="https://learn.microsoft.com/azure/cost-management-billing/reservations/save-compute-costs-reservations",
            ),
        )
