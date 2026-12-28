"""One organization, one AWS account and one Azure subscription (V1-10).

Both clouds go through their real path to the database: an Azure control answered
by a pretend Azure, an AWS draft. Everything the user sees must mix them.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.azure.disk_exports import DiskExportLink
from app.checks.azure.scan import run_azure_controls
from app.checks.azure.waste import UnattachedDisk
from app.checks.engine import CheckRegistry, persist_drafts
from app.domain.money import StaticFxRates
from app.models.cloud_account import CloudAccount
from app.models.finding import Finding
from app.models.fx_rate import FxRate
from app.models.scan import Scan
from app.models.user import User
from app.schemas.finding import MASKED_IDENTIFIER
from app.services.health_score import refresh_health_score_safely, store_health_score
from tests.checks.aws_fakes import FakeAws
from tests.checks.azure_fakes import SUBSCRIPTION, FakeAzure, FakeScanner, bill, error, resource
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

API = "/api/v1"
DISK, SNAPSHOT = "Microsoft.Compute/disks", "Microsoft.Compute/snapshots"
NOW = datetime(2027, 1, 10, 12)


async def add_subscription(db: AsyncSession, tenant: Tenant) -> CloudAccount:
    account = CloudAccount(
        user_id=tenant.user.id,
        organization_id=tenant.organization.id,
        client_id=tenant.client.id,
        provider="azure",
        account_name="acme-azure",
        account_identifier=SUBSCRIPTION,
        connection_method="app_consent",
    )
    db.add(account)
    await db.flush()
    return account


def pretend_azure(currency: str = "EUR") -> tuple[FakeAzure, Any]:
    """disk-both is unattached AND downloadable. disk-tagged is only unattached."""
    old = {"diskState": "Unattached", "LastOwnershipUpdateTime": "2026-01-01T00:00:00Z"}
    both = resource(DISK, "disk-both", tags={"env": "production", "Owner": "erp"}, **old)
    tagged = resource(DISK, "disk-tagged", tags={"Environment": "dev", "team": "data"}, **old)
    exported = {**both, "properties": {**both["properties"], "diskState": "ActiveSAS"}}
    # The export control reads the list first: each control sees its own state.
    azure = FakeAzure().provide(SNAPSHOT, []).provide(DISK, [both, tagged])
    azure.provide(
        "Microsoft.CostManagement/query", bill({both["id"]: 60.0, tagged["id"]: 40.0}, currency)
    )
    return azure, (both, tagged, exported)


async def scan_azure(
    db: AsyncSession, account: CloudAccount, currency: str = "EUR"
) -> tuple[Scan, FakeAzure]:
    await db.refresh(account)  # a refused request rolls back and expires it
    azure, (both, tagged, exported) = pretend_azure(currency)
    scanner = FakeScanner(scan_unattached_volumes=[both, tagged])
    scan = Scan(cloud_account_id=account.id, status="completed")
    db.add(scan)
    await db.flush()
    waste, export = CheckRegistry(), CheckRegistry()
    waste.register(UnattachedDisk())
    export.register(DiskExportLink())
    session = azure.session(scanner=scanner)
    result = await run_azure_controls(db, account, scan, session, FX, checks=waste)
    assert result.complete, result.error_summary()
    azure.provide(DISK, [exported])
    result = await run_azure_controls(db, account, scan, azure.session(), FX, checks=export)
    assert result.complete, result.error_summary()
    return scan, azure


@pytest.fixture
async def mixed(db_session: AsyncSession, test_user: User) -> tuple[Tenant, CloudAccount]:
    tenant = await tenant_for(db_session, test_user)
    subscription = await add_subscription(db_session, tenant)
    await add_controls(db_session, IDLE_VOLUME, PUBLIC_BUCKET)
    context = tenant.context()
    # 62.50 USD = 50 EUR: between the two Azure disks once converted, above both before.
    await persist_drafts(db_session, context, IDLE_VOLUME, [volume_draft("vol-1", "62.50")], FX)
    await persist_drafts(db_session, context, PUBLIC_BUCKET, [volume_draft("bucket", "0")], FX)
    await scan_azure(db_session, subscription)
    db_session.add(
        FxRate(
            rate_date=date(2027, 1, 8),
            currency="USD",
            units_per_eur=Decimal("1.25"),
            fetched_at=datetime(2027, 1, 8, 16),
        )
    )
    await db_session.commit()
    return tenant, subscription


def names(body: dict[str, Any]) -> list[str]:
    return [i["finding"]["resource_identifier"].rsplit("/", 1)[-1] for i in body["items"]]


async def test_one_list_ranked_in_euros_across_clouds(
    paid_authenticated_async_client: AsyncClient, mixed: tuple[Tenant, CloudAccount]
) -> None:
    body = (await paid_authenticated_async_client.get(f"{API}/actions")).json()

    # The volume has no environment tag, its account is "acme-prod": prod.
    assert names(body) == ["bucket", "disk-both", "vol-1", "disk-tagged"]
    assert [i["finding"]["provider"] for i in body["items"]] == ["aws", "azure", "aws", "azure"]
    assert [flaw["control_id"] for flaw in body["items"][1]["closes"]] == ["AZ-02"]
    assert {i["currency"] for i in body["items"]} == {"EUR"}
    assert Decimal(body["items"][2]["monthly_saving"]) == Decimal("50")
    assert Decimal(body["total_monthly_saving"]) == Decimal("150")
    assert body["flaws_by_severity"] == {"critical": 1, "high": 0, "medium": 1, "low": 0}
    lines = {
        x["resource_type"]: Decimal(x["monthly_saving"]) for x in body["saving_by_resource_type"]
    }
    assert (lines["azure_disk"], lines["ebs_volume"]) == (Decimal("100"), Decimal("50"))


async def test_each_account_can_be_shown_alone(
    paid_authenticated_async_client: AsyncClient, mixed: tuple[Tenant, CloudAccount]
) -> None:
    tenant, subscription = mixed
    for account, provider in ((tenant.account, "aws"), (subscription, "azure")):
        url = f"{API}/actions?cloud_account_id={account.id}"
        body = (await paid_authenticated_async_client.get(url)).json()
        assert {i["finding"]["provider"] for i in body["items"]} == {provider}
        assert body["total"] == 2


async def test_environment_and_owner_come_from_azure_tags_and_can_be_corrected(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    mixed: tuple[Tenant, CloudAccount],
) -> None:
    client = paid_authenticated_async_client
    body = (await client.get(f"{API}/actions")).json()
    found = {n: i["finding"] for n, i in zip(names(body), body["items"], strict=True)}
    assert (found["disk-both"]["environment"], found["disk-both"]["owner"]) == ("prod", "erp")
    assert (found["disk-tagged"]["environment"], found["disk-tagged"]["owner"]) == ("dev", "data")

    changed = await client.patch(
        f"{API}/assets/{found['disk-tagged']['resource_pk']}",
        json={"environment": "staging", "owner": "me"},
    )
    assert changed.status_code == 200, changed.text
    await scan_azure(db_session, mixed[1])  # the tags still say dev
    await db_session.commit()

    again = (await client.get(f"{API}/findings/{found['disk-tagged']['id']}")).json()
    assert (again["environment"], again["owner"]) == ("staging", "me")


async def test_statuses_work_on_azure_and_survive_a_scan(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    mixed: tuple[Tenant, CloudAccount],
) -> None:
    client = paid_authenticated_async_client
    listed = (await client.get(f"{API}/findings?limit=50")).json()["items"]
    waste = {f["resource_name"]: f["id"] for f in listed if f["control_id"] == "AZ-14"}
    url = f"{API}/findings/{waste['disk-tagged']}/status"

    assert (await client.patch(url, json={"status": "ignored"})).status_code == 422
    ignored = await client.patch(url, json={"status": "ignored", "reason": "kept for audit"})
    assert ignored.status_code == 200, ignored.text
    acknowledged = await client.patch(
        f"{API}/findings/{waste['disk-both']}/status", json={"status": "acknowledged"}
    )
    assert acknowledged.status_code == 200, acknowledged.text
    await scan_azure(db_session, mixed[1])
    await db_session.commit()

    statuses = {
        f.id.hex: f.status
        for f in (await db_session.execute(select(Finding).where(Finding.control_id == "AZ-14")))
        .scalars()
        .all()
    }
    assert sorted(statuses.values()) == ["acknowledged", "ignored"]  # and no duplicate
    assert "disk-tagged" not in names((await client.get(f"{API}/actions")).json())


async def test_the_free_plan_hides_azure_details_too(
    authenticated_async_client: AsyncClient, mixed: tuple[Tenant, CloudAccount]
) -> None:
    client = authenticated_async_client
    response = await client.get(f"{API}/actions")
    body = response.json()

    assert (len(body["items"]), body["hidden"], body["redacted"]) == (3, 1, True)
    assert {i["finding"]["provider"] for i in body["items"]} == {"aws", "azure"}
    assert {i["finding"]["resource_identifier"] for i in body["items"]} == {MASKED_IDENTIFIER}
    findings = await client.get(f"{API}/findings?limit=50")
    for hidden in (
        "disk-both",
        "disk-tagged",
        SUBSCRIPTION,
        "rg-app",
        "erp",
        "az disk",
        "westeurope",
    ):
        assert hidden not in response.text, hidden
        assert hidden not in findings.text, hidden


async def test_another_organization_sees_nothing_of_the_subscription(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession
) -> None:
    other = await make_tenant(db_session, "other@example.com")
    theirs = await add_subscription(db_session, other)
    await scan_azure(db_session, theirs)
    await db_session.commit()
    finding = (await db_session.execute(select(Finding))).scalars().first()
    assert finding is not None

    client = paid_authenticated_async_client
    assert (await client.get(f"{API}/actions")).json()["total"] == 0
    assert (await client.get(f"{API}/findings/{finding.id}")).status_code == 404
    patched = await client.patch(
        f"{API}/findings/{finding.id}/status", json={"status": "acknowledged"}
    )
    assert patched.status_code == 404
    assert (
        await client.patch(f"{API}/assets/{finding.resource_id}", json={"owner": "me"})
    ).status_code == 404


async def test_one_score_for_both_clouds_partial_until_both_bills_are_known(
    db_session: AsyncSession, mixed: tuple[Tenant, CloudAccount]
) -> None:
    tenant, subscription = mixed

    async def refresh(account: CloudAccount, session: Any) -> Any:
        return await refresh_health_score_safely(
            db_session, account=account, session=session, fx=FX, scan_complete=True, now=NOW
        )

    total = {"ResultsByTime": [{"Total": {"UnblendedCost": {"Amount": "1250", "Unit": "USD"}}}]}
    aws = FakeAws().on("ce", "get_cost_and_usage", total)
    row = await refresh(tenant.account, aws)
    assert row.partial is True and row.waste_penalty == 0

    azure = pretend_azure()[0]
    azure.provide("Microsoft.CostManagement/query", bill({"whole-subscription": 500.0}))
    row = await refresh(subscription, azure.session())
    # 150 EUR of savings on 1000 EUR (1250 USD) + 500 EUR of bills.
    assert row.partial is False
    assert row.waste_penalty == Decimal("10")
    assert row.risk_penalty == Decimal("12")  # one critical and one medium, in prod
    assert row.score == 78

    alone = await store_health_score(db_session, tenant.client, FX, NOW)
    assert alone.score == 78


@pytest.mark.parametrize("currency", ["EUR", "GBP"])
async def test_the_billing_currency_of_the_subscription_is_stored(
    db_session: AsyncSession, currency: str
) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    subscription = await add_subscription(db_session, tenant)
    assert subscription.billing_currency == "USD"  # the default, before any bill
    fx = StaticFxRates("EUR", {"GBP": Decimal("0.8")})
    azure, (both, tagged, _) = pretend_azure(currency)
    scan = Scan(cloud_account_id=subscription.id)
    db_session.add(scan)
    await db_session.flush()
    checks = CheckRegistry()
    checks.register(UnattachedDisk())
    session = azure.session(scanner=FakeScanner(scan_unattached_volumes=[both, tagged]))
    await run_azure_controls(db_session, subscription, scan, session, fx, checks=checks)
    await db_session.commit()

    await db_session.refresh(subscription)
    assert subscription.billing_currency == currency
    assert azure.count("CostManagement/query") == 1  # no extra call for the currency
    assert not azure.requests[0].url.path.endswith("CostManagement/query")  # nor a slower start
    findings = (await db_session.execute(select(Finding))).scalars().all()
    assert {f.currency for f in findings} == {currency}


async def test_an_unreadable_bill_keeps_the_known_currency(db_session: AsyncSession) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    subscription = await add_subscription(db_session, tenant)
    subscription.billing_currency = "GBP"
    for answer in (error(403, "AuthorizationFailed"), bill({})):
        azure = pretend_azure()[0]
        azure.provide("Microsoft.CostManagement/query", answer)
        scan = Scan(cloud_account_id=subscription.id)
        db_session.add(scan)
        await db_session.flush()
        await run_azure_controls(
            db_session, subscription, scan, azure.session(), FX, checks=CheckRegistry()
        )
        assert subscription.billing_currency == "GBP"
