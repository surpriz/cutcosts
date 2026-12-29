"""Health score history API (V1-02): weeks, reasons, isolation, free / paid."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import persist_drafts
from app.domain.enums import FindingStatus
from app.domain.findings_service import resolve_missing
from app.models.cloud_bill import CloudBill
from app.models.finding import Finding, HealthScore
from app.models.fx_rate import FxRate
from app.models.user import User
from app.services.health_score import store_health_score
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

URL = "/api/v1/health-score/history"
LAST_WEEK = datetime(2027, 2, 3, 8)
THIS_WEEK = datetime(2027, 2, 10, 8)
PROD = {"Environment": "prod"}


def score_row(tenant: Tenant, day: date, score: int, partial: bool = False) -> HealthScore:
    return HealthScore(
        organization_id=tenant.organization.id,
        client_id=tenant.client.id,
        date=day,
        score=score,
        risk_penalty=Decimal(100 - score),
        waste_penalty=Decimal("0"),
        partial=partial,
    )


@pytest.fixture
async def mine(db_session: AsyncSession, test_user: User) -> Tenant:
    tenant = await tenant_for(db_session, test_user)
    tenant.account.connection_status = "connected"
    await add_controls(db_session, IDLE_VOLUME, PUBLIC_BUCKET)
    db_session.add_all(
        [
            FxRate(
                rate_date=date(2027, 1, 8),
                currency="USD",
                units_per_eur=Decimal("1.25"),
                fetched_at=datetime(2027, 1, 8, 16),
            ),
            CloudBill(
                organization_id=tenant.organization.id,
                cloud_account_id=tenant.account.id,
                month=date(2027, 1, 1),
                amount=Decimal("250"),
                currency="USD",
                fetched_at=LAST_WEEK,
            ),
        ]
    )
    await db_session.commit()
    return tenant


async def scan(
    db: AsyncSession, tenant: Tenant, at: datetime, *, volumes: list[str], buckets: list[str]
) -> None:
    """What a complete scan does: store, resolve what is gone, then score."""
    seen: set[str] = set()
    for spec, names, saving in ((IDLE_VOLUME, volumes, "25"), (PUBLIC_BUCKET, buckets, "0")):
        drafts = [volume_draft(name, saving, PROD) for name in names]
        stored = await persist_drafts(db, tenant.context(), spec, drafts, FX, now=at)
        seen.update(finding.dedup_key for finding in stored)
    await resolve_missing(
        db,
        organization_id=tenant.organization.id,
        cloud_account_id=tenant.account.id,
        seen_dedup_keys=seen,
        control_ids=[IDLE_VOLUME.id, PUBLIC_BUCKET.id],
        scan_complete=True,
        now=at,
    )
    await store_health_score(db, tenant.client, FX, at)
    await db.commit()


async def get(client: AsyncClient) -> dict[str, Any]:
    response = await client.get(URL)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_one_point_per_week_and_none_for_a_week_without_scan(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    db_session.add_all(
        [
            score_row(mine, date(2025, 12, 1), 11),  # more than 52 weeks before the last one
            score_row(mine, date(2027, 1, 4), 50),
            score_row(mine, date(2027, 1, 8), 60, partial=True),
            score_row(mine, date(2027, 1, 27), 70),
        ]
    )
    await db_session.commit()

    body = await get(paid_authenticated_async_client)

    assert body["redacted"] is False
    assert [(p["week"], p["date"], p["score"], p["partial"]) for p in body["points"]] == [
        ("2027-01-04", "2027-01-08", 60, True),
        ("2027-01-25", "2027-01-27", 70, False),
    ]
    assert body["change"]["comparison"] == "no_previous_week"
    assert (body["change"]["delta"], body["change"]["reason"]) == (None, None)


async def test_a_free_account_only_gets_the_latest_score(
    authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    db_session.add_all(
        [score_row(mine, date(2027, 2, 3), 43), score_row(mine, date(2027, 2, 10), 72)]
    )
    await db_session.commit()

    plain = await get(authenticated_async_client)
    response = await authenticated_async_client.get(URL, params={"weeks": 52, "redacted": "false"})

    assert response.json() == plain
    assert (plain["redacted"], plain["change"]) == (True, None)
    assert [(p["date"], p["score"]) for p in plain["points"]] == [("2027-02-10", 72)]
    assert "43" not in response.text and "2027-02-03" not in response.text


async def test_nothing_from_another_tenant(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    victim = await make_tenant(db_session, "victim@example.com")
    victim.account.connection_status = "connected"
    await scan(db_session, victim, LAST_WEEK, volumes=["v"], buckets=["b"])
    await scan(db_session, victim, THIS_WEEK, volumes=[], buckets=[])

    assert await get(paid_authenticated_async_client) == {
        "redacted": False,
        "points": [],
        "change": None,
    }

    # With a history of my own, theirs changes neither the points nor the counts.
    await scan(db_session, mine, LAST_WEEK, volumes=[], buckets=["mine"])
    await scan(db_session, mine, THIS_WEEK, volumes=[], buckets=["mine"])
    body = await get(paid_authenticated_async_client)
    assert [p["score"] for p in body["points"]] == [90, 90]
    change = body["change"]
    assert (change["delta"], change["reason"]) == (0, None)
    assert (change["findings_resolved"], change["new_findings"]) == (0, 0)
    assert Decimal(change["savings_realized"]) == 0


async def test_anonymous_is_refused(async_client: AsyncClient) -> None:
    assert (await async_client.get(URL)).status_code in (401, 403)


@pytest.mark.parametrize(
    ("before", "after", "delta", "reason", "counts", "saved"),
    [
        ((["v"], ["b"]), (["v"], []), 10, "findings_resolved", (1, 0), "0"),
        ((["v"], ["b"]), ([], ["b"]), 10, "savings_realized", (1, 0), "20"),
        ((["v"], []), (["v"], ["b"]), -10, "new_findings", (0, 1), "0"),
        (([], ["b"]), (["v"], ["b"]), -10, "new_findings", (0, 1), "0"),
    ],
)
async def test_the_change_and_its_reason_after_two_scans(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    mine: Tenant,
    before: tuple[list[str], list[str]],
    after: tuple[list[str], list[str]],
    delta: int,
    reason: str,
    counts: tuple[int, int],
    saved: str,
) -> None:
    await scan(db_session, mine, LAST_WEEK, volumes=before[0], buckets=before[1])
    await scan(db_session, mine, THIS_WEEK, volumes=after[0], buckets=after[1])

    change = (await get(paid_authenticated_async_client))["change"]

    assert (change["comparison"], change["previous_date"]) == ("compared", "2027-02-03")
    assert (change["delta"], change["reason"]) == (delta, reason)
    assert (change["findings_resolved"], change["new_findings"]) == counts
    assert (Decimal(change["savings_realized"]), change["currency"]) == (Decimal(saved), "EUR")


async def test_a_finding_ignored_by_hand_is_not_called_resolved(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    await scan(db_session, mine, LAST_WEEK, volumes=[], buckets=["b"])
    row = (await db_session.execute(select(Finding))).scalar_one()
    row.status = FindingStatus.IGNORED.value
    await store_health_score(db_session, mine.client, FX, THIS_WEEK)
    await db_session.commit()

    change = (await get(paid_authenticated_async_client))["change"]

    assert (change["delta"], change["reason"], change["findings_resolved"]) == (10, "other", 0)


async def test_partial_against_full_gives_no_delta(
    paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
) -> None:
    db_session.add_all(
        [
            score_row(mine, date(2027, 2, 3), 90, partial=True),
            score_row(mine, date(2027, 2, 10), 70),
        ]
    )
    await db_session.commit()

    change = (await get(paid_authenticated_async_client))["change"]

    assert (change["comparison"], change["delta"], change["reason"]) == (
        "not_comparable",
        None,
        None,
    )
