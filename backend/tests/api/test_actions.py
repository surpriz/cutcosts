"""Priority actions API (V0-12): ranking, isolation, free / paid, currency."""

from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.aws.encryption import UnencryptedStorageCheck
from app.checks.engine import ControlSpec, persist_drafts
from app.domain.enums import ActionType, FindingCategory, Severity
from app.models.cloud_account import CloudAccount
from app.models.finding import HealthScore
from app.models.fx_rate import FxRate
from app.models.user import User
from tests.factories import (
    FX,
    IDLE_VOLUME,
    PUBLIC_BUCKET,
    Tenant,
    add_controls,
    make_tenant,
    tenant_for,
    volume_draft,
)

UNENCRYPTED = UnencryptedStorageCheck.spec
URL = "/api/v1/actions"
RIGHTSIZING = ControlSpec(
    id="AWS-19",
    provider="aws",
    title_en="Underused instance",
    title_fr="Instance sous-utilisée",
    action_type=ActionType.OPTIMIZE,
    finding_category=FindingCategory.RIGHTSIZING,
    default_severity=Severity.LOW,
)


@pytest.fixture
async def mine(db_session: AsyncSession, test_user: User) -> Tenant:
    tenant = await tenant_for(db_session, test_user)
    await add_controls(db_session, IDLE_VOLUME, PUBLIC_BUCKET, UNENCRYPTED)
    db_session.add(
        FxRate(
            rate_date=date(2027, 1, 8),
            currency="USD",
            units_per_eur=Decimal("1.25"),
            fetched_at=datetime(2027, 1, 8, 16),
        )
    )
    await db_session.commit()
    return tenant


async def seed(db: AsyncSession, tenant: Tenant) -> None:
    """vol-both: unattached AND unencrypted. The two others have one problem each."""
    waste = [volume_draft("vol-both", "50"), volume_draft("vol-waste", "50")]
    flaws = [volume_draft("vol-both", "0"), volume_draft("vol-flaw", "0")]
    await persist_drafts(db, tenant.context(), IDLE_VOLUME, waste, FX)
    await persist_drafts(db, tenant.context(), UNENCRYPTED, flaws, FX)
    await db.commit()


async def test_cost_and_risk_together_come_first(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    await seed(db_session, mine)

    body = (await paid_authenticated_async_client.get(URL)).json()

    names = [item["finding"]["resource_identifier"] for item in body["items"]]
    assert names[0] == "vol-both"
    assert sorted(names[1:]) == ["vol-flaw", "vol-waste"]
    first, *rest = body["items"]
    assert [flaw["control_id"] for flaw in first["closes"]] == ["AWS-11"]
    assert all(Decimal(first["priority_score"]) > Decimal(i["priority_score"]) for i in rest)
    assert (body["total"], body["hidden"], body["redacted"]) == (3, 0, False)
    assert first["finding"]["fix_guidance"]["cli"]


async def test_amounts_in_the_organization_currency_with_the_rate_date(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    await seed(db_session, mine)

    body = (await paid_authenticated_async_client.get(URL)).json()

    assert (Decimal(body["items"][0]["monthly_saving"]), body["items"][0]["currency"]) == (
        Decimal("40"),
        "EUR",
    )
    assert (Decimal(body["total_monthly_saving"]), body["currency"]) == (Decimal("80"), "EUR")
    assert body["fx_date"] == "2027-01-08"
    assert body["flaws_by_severity"] == {"critical": 0, "high": 0, "medium": 2, "low": 0}


async def test_waste_and_saving_by_resource_type(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    await seed(db_session, mine)
    address = volume_draft("eipalloc-1", "10")
    address = replace(address, resource=replace(address.resource, resource_type="elastic_ip"))
    await add_controls(db_session, RIGHTSIZING)
    await persist_drafts(db_session, mine.context(), RIGHTSIZING, [address], FX)
    await db_session.commit()

    body = (await paid_authenticated_async_client.get(URL)).json()

    # 100 USD of idle volumes and 10 USD of rightsizing, at 1.25 USD per EUR.
    assert Decimal(body["total_monthly_saving"]) == Decimal("88")
    assert Decimal(body["total_monthly_waste"]) == Decimal("80")
    lines = [
        (line["resource_type"], line["findings"], Decimal(line["monthly_saving"]))
        for line in body["saving_by_resource_type"]
    ]
    assert lines == [("ebs_volume", 2, Decimal("80")), ("elastic_ip", 1, Decimal("8"))]


async def test_unknown_rate_keeps_the_billing_currency_and_gives_no_total(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    await seed(db_session, mine)
    mine.organization.display_currency = "XOF"
    await db_session.commit()

    body = (await paid_authenticated_async_client.get(URL)).json()

    assert body["items"][0]["currency"] == "USD"
    assert Decimal(body["items"][0]["monthly_saving"]) == Decimal("50")
    assert body["total_monthly_saving"] is None


async def test_free_gets_three_redacted_actions_and_the_totals(
    authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    drafts = [volume_draft(f"vol-{n}", str(10 * n)) for n in range(1, 6)]
    await persist_drafts(db_session, mine.context(), IDLE_VOLUME, drafts, FX)
    await db_session.commit()

    first = await authenticated_async_client.get(URL)
    further = await authenticated_async_client.get(URL, params={"offset": 3, "limit": 100})
    findings = await authenticated_async_client.get(
        "/api/v1/findings", params={"offset": 3, "limit": 200}
    )

    body = first.json()
    assert (len(body["items"]), body["total"], body["hidden"]) == (3, 5, 2)
    assert Decimal(body["total_monthly_saving"]) == Decimal("120")
    seen = {item["finding"]["id"] for item in body["items"]}
    # Neither paging nor the findings route gives the two others.
    assert {item["finding"]["id"] for item in further.json()["items"]} == seen
    assert {item["id"] for item in findings.json()["items"]} == seen
    for item in body["items"]:
        for withheld in ("resource_name", "region", "monthly_cost", "fix_guidance"):
            assert withheld not in item["finding"]
    assert "vol-" not in first.text + further.text + findings.text


async def test_nothing_from_another_tenant(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    victim = await make_tenant(db_session, "victim@example.com", account_name="victim-prod")
    await seed(db_session, victim)
    db_session.add(
        HealthScore(
            organization_id=victim.organization.id,
            client_id=victim.client.id,
            date=date(2027, 1, 10),
            score=12,
            risk_penalty=Decimal("48"),
            waste_penalty=Decimal("40"),
        )
    )
    await db_session.commit()

    body = (await paid_authenticated_async_client.get(URL)).json()

    assert (body["items"], body["total"], body["health_score"]) == ([], 0, None)
    assert Decimal(body["total_monthly_saving"]) == 0
    assert sum(body["flaws_by_severity"].values()) == 0


async def test_latest_score_even_on_the_free_plan(
    authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    for day, score, partial in ((10, 60, False), (11, 72, True)):
        db_session.add(
            HealthScore(
                organization_id=mine.organization.id,
                client_id=mine.client.id,
                date=date(2027, 1, day),
                score=score,
                risk_penalty=Decimal("28"),
                waste_penalty=Decimal("0"),
                partial=partial,
            )
        )
    await db_session.commit()

    score = (await authenticated_async_client.get(URL)).json()["health_score"]

    assert (score["score"], score["partial"], score["date"]) == (72, True, "2027-01-11")


async def test_anonymous_is_refused(async_client: AsyncClient) -> None:
    assert (await async_client.get(URL)).status_code in (401, 403)


async def _second_account(db: AsyncSession, tenant: Tenant) -> Tenant:
    account = CloudAccount(
        user_id=tenant.account.user_id,
        organization_id=tenant.account.organization_id,
        client_id=tenant.account.client_id,
        provider="aws",
        account_name="other",
        account_identifier="210987654321",
    )
    db.add(account)
    await db.flush()
    return replace(tenant, account=account)


async def test_one_account_at_a_time(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    await seed(db_session, mine)
    other = await _second_account(db_session, mine)
    await persist_drafts(
        db_session, other.context(), IDLE_VOLUME, [volume_draft("vol-other", "25")], FX
    )
    await db_session.commit()
    client = paid_authenticated_async_client

    everything = (await client.get(URL)).json()
    one = (await client.get(URL, params={"cloud_account_id": str(other.account.id)})).json()

    assert (everything["total"], one["total"]) == (4, 1)
    assert one["items"][0]["finding"]["resource_identifier"] == "vol-other"
    assert Decimal(one["total_monthly_saving"]) == Decimal("20.00")
    assert [line["findings"] for line in one["saving_by_resource_type"]] == [1]
    assert set(one["flaws_by_severity"].values()) == {0}


async def test_the_account_of_another_customer_shows_nothing(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    theirs = await make_tenant(db_session, "theirs@example.com")
    await seed(db_session, theirs)

    body = (
        await paid_authenticated_async_client.get(
            URL, params={"cloud_account_id": str(theirs.account.id)}
        )
    ).json()

    assert (body["total"], body["items"], body["saving_by_resource_type"]) == (0, [], [])


async def test_the_filter_does_not_widen_the_free_preview(
    authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    """Three actions per organization, not three per account."""
    await seed(db_session, mine)
    other = await _second_account(db_session, mine)
    await persist_drafts(
        db_session, other.context(), IDLE_VOLUME, [volume_draft("vol-other", "1")], FX
    )
    await db_session.commit()

    async def ids(**params: str) -> list[str]:
        body = (await authenticated_async_client.get(URL, params=params)).json()
        return [item["finding"]["id"] for item in body["items"]]

    assert await ids(cloud_account_id=str(other.account.id)) == await ids()
