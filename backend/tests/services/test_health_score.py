"""Cloud bill and health score stored after a complete scan (V0-12)."""

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import persist_drafts
from app.domain.enums import FindingStatus
from app.models.cloud_account import CloudAccount
from app.models.cloud_bill import CloudBill
from app.models.finding import HealthScore
from app.models.scan import Scan
from app.services.cloud_bills import last_closed_month
from app.services.findings_sync import legacy_sources_complete
from app.services.health_score import LEFT_OUT_ON_PURPOSE, refresh_health_score_safely
from tests.checks.aws_fakes import FakeAws, client_error
from tests.checks.azure_fakes import SUBSCRIPTION, FakeAzure, error
from tests.factories import (
    FX,
    IDLE_VOLUME,
    PUBLIC_BUCKET,
    Tenant,
    add_controls,
    make_tenant,
    volume_draft,
)

NOW = datetime(2027, 2, 10, 8, 0)


def bill(amount: str, unit: str = "USD") -> dict[str, Any]:
    return {"ResultsByTime": [{"Total": {"UnblendedCost": {"Amount": amount, "Unit": unit}}}]}


def aws(answer: Any) -> FakeAws:
    return FakeAws().on("ce", "get_cost_and_usage", answer)


async def seed(db: AsyncSession, tenant: Tenant, **context: Any) -> None:
    """25 USD (20 EUR) of waste and one critical flaw; environment: prod."""
    await add_controls(db, IDLE_VOLUME, PUBLIC_BUCKET)
    ctx = tenant.context(**context)
    tags = {"Environment": "prod"}
    await persist_drafts(db, ctx, IDLE_VOLUME, [volume_draft("vol-1", "25", tags)], FX)
    await persist_drafts(db, ctx, PUBLIC_BUCKET, [volume_draft("bucket-1", "0", tags)], FX)
    await db.commit()


async def refresh(db: AsyncSession, tenant: Tenant, session: Any, **kw: Any) -> HealthScore | None:
    params: dict[str, Any] = {"scan_complete": True, "now": NOW, **kw}
    return await refresh_health_score_safely(
        db, account=tenant.account, session=session, fx=FX, **params
    )


@pytest.fixture
async def tenant(db_session: AsyncSession) -> Tenant:
    created = await make_tenant(db_session, "a@example.com")
    await seed(db_session, created)
    return created


@pytest.mark.parametrize(
    ("today", "month"),
    [
        (date(2027, 1, 1), date(2026, 12, 1)),
        (date(2027, 3, 31), date(2027, 2, 1)),
    ],
)
def test_last_closed_month(today: date, month: date) -> None:
    assert last_closed_month(today) == month


async def test_score_uses_the_bill_converted_to_euros(
    db_session: AsyncSession, tenant: Tenant
) -> None:
    session = aws(bill("250"))  # 200 EUR: 20 EUR of waste is 10 %

    row = await refresh(db_session, tenant, session)

    assert row is not None
    assert (row.score, row.partial, row.date) == (80, False, date(2027, 2, 10))
    assert (row.risk_penalty, row.waste_penalty) == (Decimal("10"), Decimal("10"))
    request = session.calls[0][3]
    assert request["TimePeriod"] == {"Start": "2027-01-01", "End": "2027-02-01"}
    linked = request["Filter"]["And"][0]["Dimensions"]
    assert linked == {"Key": "LINKED_ACCOUNT", "Values": [tenant.account.account_identifier]}


@pytest.mark.parametrize(
    "answer",
    [
        client_error("AccessDeniedException"),
        client_error("DataUnavailableException"),
        bill("0"),
        bill("12", "N/A"),
        {"ResultsByTime": []},
    ],
)
async def test_without_a_bill_the_score_is_partial_never_estimated(
    db_session: AsyncSession, tenant: Tenant, answer: Any
) -> None:
    row = await refresh(db_session, tenant, aws(answer))

    assert row is not None
    assert (row.score, row.partial, row.waste_penalty) == (90, True, Decimal("0"))
    assert (await db_session.execute(select(CloudBill))).first() is None


async def test_cost_explorer_is_read_once_a_day(db_session: AsyncSession, tenant: Tenant) -> None:
    session = aws(bill("250"))
    for hours in (0, 5, 25):
        await refresh(db_session, tenant, session, now=NOW + timedelta(hours=hours))
    assert session.count("get_cost_and_usage") == 2


async def test_one_row_per_day_updated_in_place(db_session: AsyncSession, tenant: Tenant) -> None:
    session = aws(bill("250"))
    for hours in (0, 2, 24):
        await refresh(db_session, tenant, session, now=NOW + timedelta(hours=hours))
    dates = (await db_session.execute(select(HealthScore.date))).scalars().all()
    assert sorted(dates) == [date(2027, 2, 10), date(2027, 2, 11)]


async def test_one_refused_check_flags_the_score_without_freezing_it(
    db_session: AsyncSession, tenant: Tenant
) -> None:
    row = await refresh(db_session, tenant, aws(bill("250")), scan_complete=False)
    assert row is not None
    assert (row.score, row.checks_incomplete, row.partial) == (80, True, False)

    # The next complete scan of the day clears the flag.
    row = await refresh(db_session, tenant, aws(bill("250")))
    assert row is not None and row.checks_incomplete is False


async def test_a_scan_where_nothing_ran_stores_nothing(
    db_session: AsyncSession, tenant: Tenant
) -> None:
    session = aws(bill("250"))
    assert await refresh(db_session, tenant, session, scan_usable=False) is None
    assert session.calls == []
    assert (await db_session.execute(select(HealthScore))).first() is None


async def test_only_the_last_scan_of_each_account_counts(
    db_session: AsyncSession, tenant: Tenant
) -> None:
    def scan(day: int, error: str | None, kind: str = "manual") -> Scan:
        return Scan(
            cloud_account_id=tenant.account.id,
            status="completed",
            scan_type=kind,
            error_message=error,
            created_at=datetime(2027, 2, day),
        )

    db_session.add_all([scan(1, None), scan(2, "Controls that could not run: AWS-12")])
    await db_session.commit()
    row = await refresh(db_session, tenant, aws(bill("250")))
    assert row is not None and row.checks_incomplete is True

    db_session.add_all([scan(3, None), scan(4, "boom", "inventory")])
    await db_session.commit()
    row = await refresh(db_session, tenant, aws(bill("250")))
    assert row is not None and row.checks_incomplete is False


async def test_second_account_without_bill_makes_the_score_partial(
    db_session: AsyncSession, tenant: Tenant
) -> None:
    other = CloudAccount(
        user_id=tenant.user.id,
        organization_id=tenant.organization.id,
        client_id=tenant.client.id,
        provider="aws",
        account_name="second",
        account_identifier="210987654321",
        connection_method="role",
        connection_status="pending",
    )
    db_session.add(other)
    await db_session.commit()

    pending = await refresh(db_session, tenant, aws(bill("250")))
    assert pending is not None and pending.partial is False

    other.connection_status = "connected"
    await db_session.commit()
    connected = await refresh(db_session, tenant, aws(bill("250")))
    assert connected is not None and connected.partial is True


async def test_only_active_findings_of_this_tenant_count(
    db_session: AsyncSession, tenant: Tenant
) -> None:
    from app.models.finding import Finding

    other = await make_tenant(db_session, "b@example.com")
    await seed(db_session, other)
    mine = await db_session.execute(
        select(Finding).where(
            Finding.organization_id == tenant.organization.id, Finding.control_id == "AWS-14"
        )
    )
    volume = mine.scalar_one()
    volume.status = FindingStatus.IGNORED.value
    await db_session.commit()

    row = await refresh(db_session, tenant, aws(bill("250")))

    assert row is not None and row.score == 90
    stored = (await db_session.execute(select(HealthScore))).scalars().all()
    assert [score.organization_id for score in stored] == [tenant.organization.id]


def test_disabled_detection_does_not_make_a_scan_incomplete() -> None:
    off = {("scan_unattached_volumes", "eu-west-3")}
    denied = {("scan_stopped_instances", "eu-west-3")}
    unrelated = {("scan_volumes_on_stopped_instances", "eu-west-3")}

    assert legacy_sources_complete(["eu-west-3"], off, off)
    assert legacy_sources_complete(["eu-west-3"], unrelated)
    assert not legacy_sources_complete(["eu-west-3"], off | denied, off)
    assert not legacy_sources_complete([], set())


# --- Azure -------------------------------------------------------------------


@pytest.fixture
async def azure_tenant(db_session: AsyncSession, tenant: Tenant) -> Tenant:
    """The same waste and flaw, on an Azure subscription."""
    tenant.account.provider = "azure"
    tenant.account.account_identifier = SUBSCRIPTION
    tenant.account.connection_method = "app_consent"
    await db_session.commit()
    return tenant


def azure_bill(*rows: list[Any]) -> FakeAzure:
    columns = [{"name": "Cost"}, {"name": "Currency"}]
    answer = {"properties": {"nextLink": None, "columns": columns, "rows": list(rows)}}
    return FakeAzure().provide("Microsoft.CostManagement/query", answer)


async def test_azure_counts_like_aws_on_its_own_bill(
    db_session: AsyncSession, azure_tenant: Tenant
) -> None:
    azure = azure_bill([200.0, "EUR"])

    row = await refresh(db_session, azure_tenant, azure.session())
    await refresh(db_session, azure_tenant, azure.session(), now=NOW + timedelta(hours=5))

    assert row is not None and (row.score, row.partial) == (80, False)
    [request] = azure.requests  # once a day
    period = json.loads(request.content)["timePeriod"]
    assert period == {"from": "2027-01-01T00:00:00Z", "to": "2027-01-31T23:59:59Z"}


@pytest.mark.parametrize(
    "azure",
    [
        azure_bill([10, "EUR"], [5, "USD"]),
        azure_bill([-3, "EUR"]),
        FakeAzure().provide("Microsoft.CostManagement/query", error(403, "AuthorizationFailed")),
    ],
    ids=["two-currencies", "refund", "refused"],
)
async def test_azure_without_a_bill_is_partial_never_estimated(
    db_session: AsyncSession, azure_tenant: Tenant, azure: FakeAzure
) -> None:
    row = await refresh(db_session, azure_tenant, azure.session())
    assert row is not None and (row.score, row.partial) == (90, True)
    assert (await db_session.execute(select(CloudBill))).first() is None


@pytest.mark.parametrize("rows", [[], [[0, "EUR"]]], ids=["no-row", "zero"])
async def test_an_empty_azure_subscription_does_not_hide_the_other_bills(
    db_session: AsyncSession, tenant: Tenant, rows: list[list[Any]]
) -> None:
    """Seen on staging: one new subscription took the waste out of the whole score."""
    await refresh(db_session, tenant, aws(bill("250")))
    empty = CloudAccount(
        user_id=tenant.user.id,
        organization_id=tenant.organization.id,
        client_id=tenant.client.id,
        provider="azure",
        account_name="new",
        account_identifier=SUBSCRIPTION,
        connection_method="app_consent",
        connection_status="connected",
    )
    db_session.add(empty)
    await db_session.commit()

    row = await refresh_health_score_safely(
        db_session,
        account=empty,
        session=azure_bill(*rows).session(),
        fx=FX,
        scan_complete=True,
        now=NOW,
    )
    assert row is not None and (row.score, row.partial) == (80, False)


async def test_a_bill_of_zero_alone_keeps_the_score_partial(
    db_session: AsyncSession, azure_tenant: Tenant
) -> None:
    row = await refresh(db_session, azure_tenant, azure_bill().session())
    assert row is not None and (row.score, row.partial) == (90, True)


async def test_the_scan_before_does_not_flag_the_one_running(
    db_session: AsyncSession, tenant: Tenant
) -> None:
    """The score is stored before the scan ends: its own last result is outdated."""
    db_session.add(
        Scan(cloud_account_id=tenant.account.id, status="completed", error_message="AZ-01 (x)")
    )
    await db_session.commit()

    row = await refresh(db_session, tenant, aws(bill("250")), scan_running=True)

    assert row is not None and row.checks_incomplete is False


async def test_checks_left_out_on_purpose_do_not_flag_the_score(
    db_session: AsyncSession, azure_tenant: Tenant
) -> None:
    note = f"{LEFT_OUT_ON_PURPOSE}: AKS workloads."
    for day, message, flagged in (
        (1, note, False),
        (2, f"Controls that could not run: AZ-05 (AuthorizationFailed) {note}", True),
    ):
        db_session.add(
            Scan(
                cloud_account_id=azure_tenant.account.id,
                status="completed",
                scan_type="manual",
                error_message=message,
                created_at=datetime(2027, 2, day),
            )
        )
        await db_session.commit()
        row = await refresh(db_session, azure_tenant, azure_bill([200.0, "EUR"]).session())
        assert row is not None and row.checks_incomplete is flagged
