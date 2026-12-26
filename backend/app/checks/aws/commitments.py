"""Steady usage paid at the on-demand price: AWS-20.

Default severity low: it costs money, it opens no hole. The ranking comes from
the saving.

The amounts are AWS's own recommendations (Cost Explorer), never an estimate of
ours: AWS sees the hourly usage and the commitments the customer already owns,
and only recommends what they do not cover. We ask for the most cautious offer:
one year, nothing paid upfront.

AWS bills the customer 0.01 USD per request: five requests per scan.
"""

from collections.abc import Iterable
from decimal import Decimal, InvalidOperation
from typing import Any

from app.checks.aws.client import AWS_CONFIG, GLOBAL_REGION
from app.checks.aws.common import AwsCheck
from app.checks.aws.finops import MISSING_COMMITMENT
from app.checks.engine.base import CheckContext, CheckFailedError, FindingDraft, ResourceRef
from app.domain.enums import DowntimeRisk
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

LOOKBACK = "THIRTY_DAYS"
OFFER = {
    "AccountScope": "LINKED",
    "LookbackPeriodInDays": LOOKBACK,
    "TermInYears": "ONE_YEAR",
    "PaymentOption": "NO_UPFRONT",
}
# Cost Explorer has too little history yet: nothing to recommend, not a failure.
_NO_DATA = ("DataUnavailableException",)

# Service name in Cost Explorer -> short name used in the resource id.
# EC2, Fargate and Lambda are left to the Savings Plan: counting reserved
# instances too would promise the same saving twice.
RESERVED_SERVICES = {
    "Amazon Relational Database Service": "rds",
    "Amazon ElastiCache": "elasticache",
    "Amazon OpenSearch Service": "opensearch",
    "Amazon Redshift": "redshift",
}

_PREREQUISITES = [
    "Delete or resize unused resources first: a commitment is billed even if usage drops",
    "Check that this usage will last at least 12 months (no migration planned)",
]


def _amount(value: Any) -> Decimal:
    """AWS sends decimals as strings. An unreadable amount must not pass for zero."""
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise CheckFailedError(MISSING_COMMITMENT.id, "UnreadableAmount") from exc
    if not amount.is_finite():
        raise CheckFailedError(MISSING_COMMITMENT.id, "UnreadableAmount")
    return amount


class MissingCommitmentCheck(AwsCheck):
    spec = MISSING_COMMITMENT
    required_actions = (
        "ce:GetSavingsPlansPurchaseRecommendation",
        "ce:GetReservationPurchaseRecommendation",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        aws = self.caller()
        drafts: list[FindingDraft] = []
        async with self.session(context).client(
            "ce", region_name=GLOBAL_REGION, config=AWS_CONFIG
        ) as ce:
            response = await aws.call(
                ce,
                "get_savings_plans_purchase_recommendation",
                absent=_NO_DATA,
                SavingsPlansType="COMPUTE_SP",
                # A management account sees its whole organization.
                Filter={
                    "Dimensions": {
                        "Key": "LINKED_ACCOUNT",
                        "Values": [context.account_identifier],
                    }
                },
                **OFFER,
            )
            drafts += self._savings_plan(context, response or {})
            for service, short in RESERVED_SERVICES.items():
                try:
                    response = await aws.call(
                        ce,
                        "get_reservation_purchase_recommendation",
                        absent=_NO_DATA,
                        Service=service,
                        **OFFER,
                    )
                    drafts += self._reserved(context, service, short, response or {})
                except CheckFailedError as exc:
                    # Keep what is already proven; the control still counts as failed.
                    raise CheckFailedError(
                        self.spec.id, exc.code, exc.detail, partial=drafts
                    ) from exc
        return drafts

    def _savings_plan(self, context: CheckContext, response: dict[str, Any]) -> list[FindingDraft]:
        summary = response.get("SavingsPlansPurchaseRecommendation", {}).get(
            "SavingsPlansPurchaseRecommendationSummary"
        )
        if not summary:
            return []
        saving = _amount(summary.get("EstimatedMonthlySavingsAmount", "0"))
        if saving <= 0:
            return []
        currency = str(summary.get("CurrencyCode") or context.billing_currency)
        hourly = _amount(summary.get("HourlyCommitmentToPurchase"))
        spend = _amount(summary.get("CurrentOnDemandSpend", "0"))
        return [
            FindingDraft(
                resource=ResourceRef(
                    resource_id=f"{context.account_identifier}:savings-plan:compute",
                    resource_type="savings_plan",
                    name=context.account_name,
                ),
                # On-demand spend over the 30-day lookback, so a monthly amount.
                monthly_cost=Money(max(spend, saving), currency),
                monthly_saving=Money(saving, currency),
                evidence={
                    "source": "aws_cost_explorer",
                    "plan": "compute",
                    "hourly_commitment": str(hourly),
                    "currency": currency,
                    "saving_percent": summary.get("EstimatedSavingsPercentage"),
                    **OFFER,
                },
                fix_guidance=self._guidance(
                    summary_en=(
                        f"Review a 1-year Compute Savings Plan of {hourly} {currency} per hour, "
                        "with nothing to pay upfront."
                    ),
                    summary_fr=(
                        f"Étudier un Savings Plan Compute d'un an à {hourly} {currency} par heure, "
                        "sans paiement initial."
                    ),
                    cli=(
                        "aws ce get-savings-plans-purchase-recommendation "
                        "--savings-plans-type COMPUTE_SP --term-in-years ONE_YEAR "
                        f"--payment-option NO_UPFRONT --lookback-period-in-days {LOOKBACK}"
                    ),
                    docs_url="https://docs.aws.amazon.com/savingsplans/latest/userguide/sp-recommendations.html",
                ),
            )
        ]

    def _reserved(
        self, context: CheckContext, service: str, short: str, response: dict[str, Any]
    ) -> list[FindingDraft]:
        details = [
            detail
            for recommendation in response.get("Recommendations") or []
            for detail in recommendation.get("RecommendationDetails") or []
            if detail.get("AccountId") in (None, "", context.account_identifier)
        ]
        saving = _total(details, "EstimatedMonthlySavingsAmount")
        if saving <= 0:
            return []
        currency = str(details[0].get("CurrencyCode") or context.billing_currency)
        cost = _total(details, "EstimatedMonthlyOnDemandCost")
        return [
            FindingDraft(
                resource=ResourceRef(
                    resource_id=f"{context.account_identifier}:reserved:{short}",
                    resource_type="reserved_instances",
                    name=f"{service} ({context.account_name})",
                ),
                monthly_cost=Money(max(cost, saving), currency),
                monthly_saving=Money(saving, currency),
                evidence={
                    "source": "aws_cost_explorer",
                    "service": service,
                    "purchases": [
                        {
                            "count": detail.get("RecommendedNumberOfInstancesToPurchase"),
                            "monthly_saving": detail.get("EstimatedMonthlySavingsAmount"),
                            "break_even_months": detail.get("EstimatedBreakEvenInMonths"),
                        }
                        for detail in details
                    ],
                    "currency": currency,
                    **OFFER,
                },
                fix_guidance=self._guidance(
                    summary_en=(
                        f"Review 1-year reservations for {service}, with nothing to pay upfront."
                    ),
                    summary_fr=(
                        f"Étudier des réservations d'un an pour {service}, sans paiement initial."
                    ),
                    cli=(
                        "aws ce get-reservation-purchase-recommendation "
                        f'--service "{service}" --term-in-years ONE_YEAR '
                        f"--payment-option NO_UPFRONT --lookback-period-in-days {LOOKBACK}"
                    ),
                    docs_url="https://docs.aws.amazon.com/cost-management/latest/userguide/ri-recommendations.html",
                ),
            )
        ]

    @staticmethod
    def _guidance(*, summary_en: str, summary_fr: str, cli: str, docs_url: str) -> FixGuidance:
        return FixGuidance(
            summary_en=summary_en,
            summary_fr=summary_fr,
            why_en=(
                "This usage has been steady for 30 days and is billed at the on-demand price. "
                "AWS charges less for the same usage in exchange for a commitment."
            ),
            why_fr=(
                "Cet usage est stable depuis 30 jours et facturé au tarif à la demande. "
                "AWS le facture moins cher en échange d'un engagement."
            ),
            # Shows the offer in detail. Buying stays a decision made in the console.
            cli=cli,
            downtime_risk=DowntimeRisk.NONE,
            reversible=False,
            prerequisites=_PREREQUISITES,
            docs_url=docs_url,
        )


def _total(details: Iterable[dict[str, Any]], key: str) -> Decimal:
    return sum((_amount(detail.get(key, "0")) for detail in details), Decimal("0"))
