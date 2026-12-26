"""AWS-20: the savings AWS itself recommends, and nothing we made up."""

from decimal import Decimal
from typing import Any

import botocore.session
import pytest
from botocore.validate import ParamValidator

from app.checks.aws.commitments import RESERVED_SERVICES, MissingCommitmentCheck
from app.checks.engine.base import CheckFailedError
from app.domain.enums import ActionType
from app.domain.money import Money
from tests.checks.aws_fakes import FakeAws, client_error, context

ACCOUNT = "123456789012"
RDS = "Amazon Relational Database Service"
PLAN = {
    "CurrencyCode": "USD",
    "HourlyCommitmentToPurchase": "0.914",
    "CurrentOnDemandSpend": "1650.20",
    "EstimatedMonthlySavingsAmount": "441.75",
    "EstimatedSavingsPercentage": "27",
}


def reservation(saving: str = "120.50", account: str = ACCOUNT) -> dict[str, Any]:
    return {
        "AccountId": account,
        "CurrencyCode": "USD",
        "RecommendedNumberOfInstancesToPurchase": "2",
        "EstimatedMonthlySavingsAmount": saving,
        "EstimatedMonthlyOnDemandCost": "380",
        "EstimatedBreakEvenInMonths": "0",
    }


def cost_explorer(plan: Any = None, reserved: dict[str, Any] | None = None) -> FakeAws:
    def reservations(**params: Any) -> Any:
        answer = (reserved or {}).get(params["Service"], [])
        if isinstance(answer, Exception):
            return answer
        return {"Recommendations": [{"RecommendationDetails": answer}]}

    summary = {"SavingsPlansPurchaseRecommendationSummary": plan} if plan else {}
    return (
        FakeAws()
        .on(
            "ce",
            "get_savings_plans_purchase_recommendation",
            {"SavingsPlansPurchaseRecommendation": summary},
        )
        .on("ce", "get_reservation_purchase_recommendation", reservations)
    )


async def test_the_recommendations_of_aws_become_findings() -> None:
    aws = cost_explorer(PLAN, {RDS: [reservation(), reservation("30")]})

    plan, rds = await MissingCommitmentCheck().run(context(aws))

    assert MissingCommitmentCheck.spec.action_type is ActionType.OPTIMIZE
    assert plan.monthly_saving == Money(Decimal("441.75"), "USD")
    assert plan.monthly_cost == Money(Decimal("1650.20"), "USD")
    assert "0.914 USD" in plan.fix_guidance.summary_fr
    assert rds.monthly_saving == Money(Decimal("150.50"), "USD")
    assert rds.monthly_cost == Money(Decimal("760"), "USD")
    assert plan.resource.resource_id != rds.resource.resource_id
    for draft in (plan, rds):
        # A commitment cannot be undone, and the command only reads.
        assert draft.fix_guidance.reversible is False
        assert draft.fix_guidance.prerequisites
        assert draft.fix_guidance.cli.startswith("aws ce get-")


async def test_a_covered_account_has_no_finding() -> None:
    aws = cost_explorer({**PLAN, "EstimatedMonthlySavingsAmount": "0"})
    assert await MissingCommitmentCheck().run(context(aws)) == []
    assert await MissingCommitmentCheck().run(context(cost_explorer())) == []
    # AWS bills each request: one for the plan, one per reserved service.
    assert len(aws.calls) == 1 + len(RESERVED_SERVICES)


async def test_other_accounts_of_the_organization_are_left_out() -> None:
    aws = cost_explorer(PLAN, {RDS: [reservation(account="999999999999")]})

    drafts = await MissingCommitmentCheck().run(context(aws))

    assert [d.resource.resource_type for d in drafts] == ["savings_plan"]
    [plan_call] = [c for c in aws.calls if "savings_plans" in c[2]]
    assert plan_call[3]["Filter"]["Dimensions"]["Values"] == [ACCOUNT]


async def test_an_account_with_too_little_history_is_not_a_failure() -> None:
    aws = cost_explorer(None, {RDS: client_error("DataUnavailableException")})
    assert await MissingCommitmentCheck().run(context(aws)) == []


async def test_a_role_without_the_new_permissions_fails_and_says_so() -> None:
    aws = FakeAws().on(
        "ce",
        "get_savings_plans_purchase_recommendation",
        client_error("AccessDeniedException"),
    )
    with pytest.raises(CheckFailedError) as raised:
        await MissingCommitmentCheck().run(context(aws))
    assert raised.value.code == "AccessDeniedException"


async def test_what_was_found_before_a_failure_is_kept() -> None:
    aws = cost_explorer(PLAN, {RDS: client_error("AccessDeniedException")})
    with pytest.raises(CheckFailedError) as raised:
        await MissingCommitmentCheck().run(context(aws))
    assert [d.resource.resource_type for d in raised.value.partial] == ["savings_plan"]


@pytest.mark.parametrize("amount", ["", "n/a", "NaN"])
async def test_an_unreadable_amount_is_never_shown(amount: str) -> None:
    aws = cost_explorer({**PLAN, "EstimatedMonthlySavingsAmount": amount})
    with pytest.raises(CheckFailedError) as raised:
        await MissingCommitmentCheck().run(context(aws))
    assert raised.value.code == "UnreadableAmount"


async def test_requests_match_what_cost_explorer_accepts() -> None:
    aws = cost_explorer(PLAN)
    await MissingCommitmentCheck().run(context(aws))

    model = botocore.session.get_session().get_service_model("ce")
    for _, _, operation, params in aws.calls:
        shape = model.operation_model(xform_to_api(operation)).input_shape
        report = ParamValidator().validate(params, shape)
        assert not report.has_errors(), report.generate_report()


def xform_to_api(operation: str) -> str:
    return "".join(word.capitalize() for word in operation.split("_"))
