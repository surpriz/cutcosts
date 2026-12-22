"""Pricing grid: Starter is sold, Pro and Enterprise are retired, paid = priced."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.paywall_dependencies import get_paywall_context
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.schemas.subscription import CreateCheckoutSessionRequest
from app.services import subscription_service as service_module
from app.services.subscription_service import SubscriptionService


def make_plan(name: str, price: str, active: bool = True) -> SubscriptionPlan:
    return SubscriptionPlan(
        name=name,
        display_name=name.title(),
        description=None,
        price_monthly=Decimal(price),
        currency="EUR",
        max_scans_per_month=None,
        max_cloud_accounts=5,
        has_ai_chat=True,
        has_impact_tracking=True,
        has_email_notifications=True,
        has_api_access=False,
        has_priority_support=False,
        is_active=active,
    )


@pytest.fixture
async def grid(db_session: AsyncSession) -> dict[str, SubscriptionPlan]:
    plans = {
        "starter": make_plan("starter", "149.00"),
        "pro": make_plan("pro", "29.00", active=False),
    }
    db_session.add_all(plans.values())
    await db_session.commit()
    return plans


@pytest.fixture
def fake_stripe(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Record checkout sessions instead of calling Stripe."""
    calls: list[dict] = []

    def create_session(**kwargs: object) -> SimpleNamespace:
        calls.append(kwargs)
        return SimpleNamespace(id="cs_test_1", url="https://checkout.stripe.test/cs_test_1")

    monkeypatch.setattr(
        service_module.stripe.Customer,
        "create",
        lambda **kwargs: SimpleNamespace(id="cus_test_1"),
    )
    monkeypatch.setattr(service_module.stripe.checkout.Session, "create", create_session)
    return calls


async def subscribe(db: AsyncSession, user: User, plan: SubscriptionPlan) -> None:
    db.add(UserSubscription(user_id=user.id, plan_id=plan.id, status="active"))
    await db.commit()


async def test_a_starter_subscription_unlocks_paid_details(
    db_session: AsyncSession, test_user: User, grid: dict[str, SubscriptionPlan]
) -> None:
    await subscribe(db_session, test_user, grid["starter"])

    context = await get_paywall_context(test_user, db_session)

    assert context.is_paid is True
    assert context.plan_name == "starter"


async def test_the_free_plan_stays_unpaid(
    db_session: AsyncSession, test_user: User, free_subscription_plan: SubscriptionPlan
) -> None:
    await subscribe(db_session, test_user, free_subscription_plan)

    context = await get_paywall_context(test_user, db_session)

    assert context.is_paid is False


async def test_a_retired_plan_still_counts_as_paid_for_its_subscribers(
    db_session: AsyncSession, test_user: User, grid: dict[str, SubscriptionPlan]
) -> None:
    await subscribe(db_session, test_user, grid["pro"])

    context = await get_paywall_context(test_user, db_session)

    assert context.is_paid is True


async def test_only_active_plans_are_listed(
    db_session: AsyncSession, grid: dict[str, SubscriptionPlan]
) -> None:
    names = [plan.name for plan in await SubscriptionService(db_session).get_all_active_plans()]

    assert names == ["free", "starter"]


async def test_checkout_uses_the_price_id_from_the_environment(
    db_session: AsyncSession,
    test_user: User,
    grid: dict[str, SubscriptionPlan],
    fake_stripe: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "STRIPE_PRICE_ID_STARTER", "price_starter_env")

    session = await SubscriptionService(db_session).create_checkout_session(
        test_user, "starter", "https://app.test/ok", "https://app.test/ko"
    )

    assert session["url"] == "https://checkout.stripe.test/cs_test_1"
    assert fake_stripe[0]["line_items"] == [{"price": "price_starter_env", "quantity": 1}]
    assert fake_stripe[0]["metadata"]["plan_id"] == str(grid["starter"].id)


async def test_checkout_refuses_a_plan_without_a_price_id(
    db_session: AsyncSession,
    test_user: User,
    grid: dict[str, SubscriptionPlan],
    fake_stripe: list[dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "STRIPE_PRICE_ID_STARTER", "")

    with pytest.raises(ValueError, match="Stripe Price ID not configured"):
        await SubscriptionService(db_session).create_checkout_session(
            test_user, "starter", "https://app.test/ok", "https://app.test/ko"
        )
    assert fake_stripe == []


@pytest.mark.parametrize("plan_name", ["pro", "free"])
async def test_checkout_refuses_retired_and_free_plans(
    db_session: AsyncSession,
    test_user: User,
    grid: dict[str, SubscriptionPlan],
    fake_stripe: list[dict],
    plan_name: str,
) -> None:
    with pytest.raises(ValueError):
        await SubscriptionService(db_session).create_checkout_session(
            test_user, plan_name, "https://app.test/ok", "https://app.test/ko"
        )
    assert fake_stripe == []


def test_checkout_request_accepts_starter_and_rejects_garbage() -> None:
    request = CreateCheckoutSessionRequest(
        plan_name="starter", success_url="https://a.test", cancel_url="https://b.test"
    )
    assert request.plan_name == "starter"

    with pytest.raises(ValidationError):
        CreateCheckoutSessionRequest(
            plan_name="starter'; DROP TABLE", success_url="x", cancel_url="y"
        )
