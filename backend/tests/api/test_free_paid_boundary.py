"""Free / paid boundary (V0-13): no paid data leaves the API on a free plan.

Every endpoint that serves findings or detected resources is called directly,
as a script would, with a free account whose data is full of recognizable
values. Neither the values nor the paid fields may come back.
"""

import re
import uuid
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.routing import APIRoute
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import persist_drafts
from app.core.security import create_access_token
from app.domain.enums import FindingStatus, MemberRole
from app.domain.money import Money
from app.main import app
from app.models.all_cloud_resource import AllCloudResource
from app.models.finding import Finding, Report
from app.models.organization import Member
from app.models.orphan_resource import OrphanResource
from app.models.scan import Scan
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.schemas.finding import MASKED_IDENTIFIER, FindingOut, FindingPreview
from app.services import chat_service
from tests.factories import FX, IDLE_VOLUME, Tenant, add_controls, tenant_for, volume_draft

API = "/api/v1"
REGION = "zz-hidden-9"
UNIT_COST = "731.77"
SECRETS = (
    "vol-hidden",
    "name-hidden",
    "owner-hidden",
    "evidence-hidden",
    "reason-hidden",
    "delete-volume",
    UNIT_COST,
)
PAID_KEYS = frozenset(
    {
        "resource_id",
        "resource_pk",
        "resource_name",
        "region",
        "owner",
        "monthly_cost",
        "estimated_monthly_cost",
        "evidence",
        "fix_guidance",
        "ignore_reason",
        "resource_metadata",
        "tags",
        "optimization_recommendations",
    }
)
SERVED_PREFIXES = (
    "findings",
    "actions",
    "health-score",
    "reports",
    "assets",
    "resources",
    "scans",
    "inventory",
    "notifications",
)

# (method, path, expected status on a free plan). 200 answers are inspected.
CASES = [
    ("GET", "/findings", 200),
    ("GET", "/findings?limit=200&offset=3", 200),
    ("GET", "/findings?status=ignored", 200),
    ("GET", "/findings/{previewed}", 200),
    ("GET", "/findings/{withheld}", 402),
    ("GET", "/findings/{ignored}", 402),
    ("PATCH", "/findings/{previewed}/status", 403),
    ("PATCH", "/assets/{asset}", 403),
    ("GET", "/actions", 200),
    ("GET", "/actions?limit=100&offset=3", 200),
    ("GET", "/health-score/history", 200),
    ("GET", "/reports", 200),
    ("POST", "/reports", 402),
    ("PATCH", "/reports/settings", 402),
    ("GET", "/reports/{report}/pdf", 402),
    ("GET", "/resources/", 200),
    ("GET", "/resources/?cloud_account_id={account}", 200),
    ("GET", "/resources/stats", 200),
    ("GET", "/resources/top-cost", 402),
    ("GET", "/resources/{orphan}", 402),
    ("PATCH", "/resources/{orphan}", 403),
    ("DELETE", "/resources/{orphan}", 403),
    ("GET", "/scans/", 200),
    ("GET", "/scans/summary", 200),
    ("GET", "/scans/account/{account}", 200),
    ("GET", "/scans/{latest_scan}", 200),
    ("GET", "/scans/{old_scan}", 402),
    ("GET", "/scans/{latest_scan}/progress", 200),
    ("GET", "/inventory/stats?cloud_account_id={account}", 200),
    ("GET", "/inventory/cost-breakdown?cloud_account_id={account}", 200),
    ("GET", "/inventory/high-cost-resources?cloud_account_id={account}", 402),
    ("GET", "/inventory/optimizable-resources?cloud_account_id={account}", 402),
    ("GET", "/inventory/resources?cloud_account_id={account}", 402),
    ("GET", "/inventory/resources/{inventory}", 402),
    ("GET", "/notifications/settings", 200),
    ("PATCH", "/notifications/preferences", 200),
    ("POST", "/notifications/rules", 403),
    ("GET", "/notifications/channels", 200),
    ("POST", "/notifications/channels/slack/start", 403),
    ("POST", "/notifications/channels/slack/finish", 403),
    ("POST", "/notifications/channels/teams", 403),
]
BODIES = {
    "/reports": {"locale": "en"},
    "/reports/settings": {"locale": "fr"},
    "/findings/{previewed}/status": {"status": "acknowledged"},
    "/assets/{asset}": {"owner": "me"},
    "/resources/{orphan}": {"status": "ignored"},
    "/notifications/preferences": {"weekly_digest": False},
    "/notifications/rules": {"match": "owner", "address": "a@partner.example"},
    "/notifications/channels/slack/finish": {"code": "c", "state": "s"},
    "/notifications/channels/teams": {"name": "n", "url": "https://x.logic.azure.com/w?sig=s"},
}
# Totals over all resources. Their figures and regions are aggregates, and one
# resource of a kind makes the total equal to its cost.
AGGREGATES = ("/resources/stats", "/scans/summary", "/inventory/stats", "/inventory/cost-breakdown")
# Start a scan, or act on an alert rule or link: nothing about a finding comes back.
NOT_SERVING = {
    ("POST", "/scans/"),
    ("POST", "/scans/inventory"),
    # Public link of the monthly email: turns it off, answers 204.
    ("POST", "/reports/unsubscribe"),
    ("DELETE", "/notifications/rules/{rule}"),
    ("POST", "/notifications/rules/{rule}/resend"),
    ("PATCH", "/notifications/channels/{channel}"),
    ("POST", "/notifications/channels/{channel}/test"),
    ("DELETE", "/notifications/channels/{channel}"),
    ("POST", "/notifications/confirm"),
    ("POST", "/notifications/unsubscribe"),
    ("POST", "/notifications/unsubscribe/one-click"),
}


def _orphan(tenant: Tenant, scan: Scan) -> OrphanResource:
    return OrphanResource(
        id=uuid.uuid4(),
        scan_id=scan.id,
        cloud_account_id=tenant.account.id,
        resource_type="ebs_volume",
        resource_id="vol-hidden-legacy",
        resource_name="name-hidden-legacy",
        region=REGION,
        estimated_monthly_cost=float(UNIT_COST),
        resource_metadata={"note": "evidence-hidden"},
        # Before the date that used to keep old scans readable for free.
        created_at=scan.created_at,
    )


@pytest.fixture
async def ids(db_session: AsyncSession, test_user: User) -> dict[str, str]:
    """A tenant with 5 findings, 2 completed scans and an inventory."""
    tenant = await tenant_for(db_session, test_user)
    await add_controls(db_session, IDLE_VOLUME)
    drafts = []
    for n in range(1, 6):
        draft = volume_draft(f"vol-hidden-{n}", str(10 * n), tags={"Owner": "owner-hidden"})
        drafts.append(
            replace(
                draft,
                resource=replace(draft.resource, name=f"name-hidden-{n}", region=REGION),
                monthly_cost=Money(Decimal(UNIT_COST), "USD"),
                evidence={"state": "evidence-hidden"},
            )
        )
    findings = await persist_drafts(db_session, tenant.context(), IDLE_VOLUME, drafts, FX)
    ignored, withheld, *_, top = findings
    ignored.status = FindingStatus.IGNORED.value
    ignored.ignore_reason = "reason-hidden"

    scans = [
        Scan(
            id=uuid.uuid4(),
            cloud_account_id=tenant.account.id,
            status="completed",
            scan_type="manual",
            orphan_resources_found=1,
            estimated_monthly_waste=waste,
            created_at=created_at,
            completed_at=created_at,
        )
        for created_at, waste in ((datetime(2026, 1, 5), 11.0), (datetime(2026, 2, 5), 22.0))
    ]
    old_scan, latest_scan = scans
    inventory_scan = Scan(
        id=uuid.uuid4(),
        cloud_account_id=tenant.account.id,
        status="completed",
        scan_type="inventory",
        created_at=datetime(2026, 2, 6),
    )
    db_session.add_all([*scans, inventory_scan])
    await db_session.flush()
    orphan = _orphan(tenant, latest_scan)
    inventory = AllCloudResource(
        id=uuid.uuid4(),
        scan_id=inventory_scan.id,
        cloud_account_id=tenant.account.id,
        resource_type="ec2_instance",
        resource_id="vol-hidden-inventory",
        resource_name="name-hidden-inventory",
        region=REGION,
        estimated_monthly_cost=float(UNIT_COST),
        is_optimizable=True,
        potential_monthly_savings=5.0,
        tags={"Owner": "owner-hidden"},
    )
    # Written while the organization was paying.
    report = Report(
        id=uuid.uuid4(),
        organization_id=tenant.organization.id,
        client_id=tenant.client.id,
        period="2026-01",
        locale="en",
        status="ready",
        pdf=b"%PDF vol-hidden",
    )
    db_session.add_all([orphan, _orphan(tenant, old_scan), inventory, report])
    await db_session.commit()
    return {
        "account": str(tenant.account.id),
        "previewed": str(top.id),
        "withheld": str(withheld.id),
        "ignored": str(ignored.id),
        "asset": str(top.resource_id),
        "orphan": str(orphan.id),
        "old_scan": str(old_scan.id),
        "latest_scan": str(latest_scan.id),
        "inventory": str(inventory.id),
        "report": str(report.id),
    }


def _filled(payload: Any) -> Iterator[tuple[str, Any]]:
    """Every (key, value) of a JSON document that holds something."""
    if isinstance(payload, dict):
        for key, value in payload.items():
            if value is not None:
                yield key, value
            yield from _filled(value)
    elif isinstance(payload, list):
        for item in payload:
            yield from _filled(item)


@pytest.mark.parametrize(("method", "path", "expected"), CASES)
async def test_a_free_account_gets_no_paid_field(
    method: str,
    path: str,
    expected: int,
    authenticated_async_client: AsyncClient,
    ids: dict[str, str],
) -> None:
    response = await authenticated_async_client.request(
        method, API + path.format(**ids), json=BODIES.get(path)
    )

    assert response.status_code == expected, response.text
    aggregate = path.split("?")[0] in AGGREGATES
    for secret in SECRETS:
        if not (aggregate and secret == UNIT_COST):
            assert secret not in response.text
    if expected != 200:
        assert set(response.json()) == {"detail"}
    elif not aggregate:
        assert REGION not in response.text
        leaked = {key for key, value in _filled(response.json()) if key in PAID_KEYS and value}
        assert leaked == set()


async def test_the_same_calls_do_return_the_details_on_a_paid_plan(
    paid_authenticated_async_client: AsyncClient, ids: dict[str, str]
) -> None:
    """Without this, the test above could pass on empty answers."""
    for path, secrets in {
        "/findings": SECRETS,
        "/findings/{withheld}": ("vol-hidden", "name-hidden", UNIT_COST, "delete-volume", REGION),
        "/actions": ("vol-hidden", "owner-hidden", "evidence-hidden", "delete-volume", REGION),
        "/reports/{report}/pdf": ("vol-hidden",),
        "/resources/": ("vol-hidden", "name-hidden", UNIT_COST, REGION),
        "/scans/{latest_scan}": ("vol-hidden", UNIT_COST, REGION),
        "/scans/{old_scan}": ("vol-hidden", UNIT_COST, REGION),
        "/inventory/resources?cloud_account_id={account}": ("vol-hidden", "owner-hidden"),
    }.items():
        response = await paid_authenticated_async_client.get(API + path.format(**ids))
        assert response.status_code == 200, path
        for secret in secrets:
            assert secret in response.text, (path, secret)


def test_every_findings_route_is_covered() -> None:
    """A new endpoint must be added to CASES (or to NOT_SERVING, with a reason)."""

    def shape(path: str) -> str:
        return re.sub(r"\{[^}]+\}", "{}", path.split("?")[0]).rstrip("/")

    covered = {(method, shape(path)) for method, path, _ in CASES}
    covered |= {(method, shape(path)) for method, path in NOT_SERVING}
    missing = set()
    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith(f"{API}/"):
            continue
        path = route.path.removeprefix(API)
        if path.split("/")[1] not in SERVED_PREFIXES:
            continue
        for method in route.methods:
            # Deleting a scan answers 204 without a body.
            if method == "DELETE" and path.startswith("/scans"):
                continue
            if (method, shape(path)) not in covered:
                missing.add((method, path))
    assert missing == set()


async def test_the_free_preview_keeps_what_section_11_promises(
    authenticated_async_client: AsyncClient, ids: dict[str, str]
) -> None:
    body = (await authenticated_async_client.get(f"{API}/actions")).json()

    assert len(body["items"]) == 3
    assert (body["total"], body["hidden"], body["redacted"]) == (4, 1, True)
    finding = body["items"][0]["finding"]
    assert finding["id"] == ids["previewed"]
    assert finding["resource_identifier"] == MASKED_IDENTIFIER
    assert (finding["resource_type"], finding["severity"]) == ("ebs_volume", "low")
    assert Decimal(finding["monthly_saving"]) == Decimal("50")
    assert set(body["flaws_by_severity"]) == {"critical", "high", "medium", "low"}
    [line] = body["saving_by_resource_type"]
    assert (line["resource_type"], line["findings"]) == ("ebs_volume", 4)
    assert "total_monthly_waste" in body
    assert "health_score" in body


async def test_free_scan_list_stops_at_the_latest_results(
    authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    ids: dict[str, str],
) -> None:
    running = Scan(
        id=uuid.uuid4(),
        cloud_account_id=uuid.UUID(ids["account"]),
        status="in_progress",
        scan_type="manual",
        created_at=datetime(2026, 3, 1),
    )
    db_session.add(running)
    await db_session.commit()
    running_id = str(running.id)

    for path in ("/scans/", f"/scans/account/{ids['account']}"):
        listed = (await authenticated_async_client.get(API + path)).json()
        # The running scan shows, and does not hide the last results.
        assert [scan["id"] for scan in listed] == [running_id, ids["latest_scan"]]


async def test_paid_scan_list_keeps_the_history(
    paid_authenticated_async_client: AsyncClient, ids: dict[str, str]
) -> None:
    listed = (await paid_authenticated_async_client.get(f"{API}/scans/")).json()

    assert [scan["id"] for scan in listed] == [ids["latest_scan"], ids["old_scan"]]


async def test_every_member_sees_what_the_owner_pays_for(
    async_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    pro_subscription_plan: SubscriptionPlan,
    free_subscription_plan: SubscriptionPlan,
    ids: dict[str, str],
) -> None:
    """The plan is the organization's: a viewer's own free plan changes nothing."""
    tenant_id = (await db_session.get_one(Finding, uuid.UUID(ids["previewed"]))).organization_id
    viewer = User(
        email="viewer@example.com", hashed_password="x", is_active=True, email_verified=True
    )
    db_session.add(viewer)
    await db_session.flush()
    db_session.add_all(
        [
            Member(organization_id=tenant_id, user_id=viewer.id, role=MemberRole.VIEWER.value),
            UserSubscription(user_id=viewer.id, plan_id=free_subscription_plan.id, status="active"),
        ]
    )
    owned = UserSubscription(
        user_id=test_user.id, plan_id=pro_subscription_plan.id, status="active"
    )
    db_session.add(owned)
    await db_session.commit()
    token = create_access_token(data={"sub": str(viewer.id)}, expires_delta=timedelta(minutes=5))
    headers = {"Authorization": f"Bearer {token}"}

    paid = await async_client.get(f"{API}/findings", headers=headers)
    owned.status = "canceled"
    await db_session.commit()
    free = await async_client.get(f"{API}/findings", headers=headers)

    assert paid.json()["redacted"] is False
    assert "vol-hidden" in paid.text
    assert free.json()["redacted"] is True
    assert "vol-hidden" not in free.text


async def test_a_foreign_finding_is_not_found_rather_than_paid(
    authenticated_async_client: AsyncClient, db_session: AsyncSession, ids: dict[str, str]
) -> None:
    stranger = User(
        email="stranger@example.com", hashed_password="x", is_active=True, email_verified=True
    )
    db_session.add(stranger)
    await db_session.flush()
    theirs = await tenant_for(db_session, stranger)
    [finding] = await persist_drafts(
        db_session, theirs.context(), IDLE_VOLUME, [volume_draft("vol-theirs")], FX
    )
    await db_session.commit()

    response = await authenticated_async_client.get(f"{API}/findings/{finding.id}")

    assert response.status_code == 404


def test_the_preview_model_has_no_paid_field() -> None:
    preview = set(FindingPreview.model_fields)

    assert not preview & PAID_KEYS
    assert preview < set(FindingOut.model_fields)


async def test_another_customer_paying_unlocks_nothing_here(
    authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    pro_subscription_plan: SubscriptionPlan,
    ids: dict[str, str],
) -> None:
    payer = User(email="payer@example.com", hashed_password="x", is_active=True)
    db_session.add(payer)
    await db_session.flush()
    await tenant_for(db_session, payer)
    db_session.add(
        UserSubscription(user_id=payer.id, plan_id=pro_subscription_plan.id, status="active")
    )
    await db_session.commit()

    response = await authenticated_async_client.get(f"{API}/findings")

    assert response.json()["redacted"] is True
    assert "vol-hidden" not in response.text


async def test_a_viewer_of_a_paid_organization_cannot_change_resources(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    ids: dict[str, str],
) -> None:
    result = await db_session.execute(select(Member).where(Member.user_id == test_user.id))
    membership = result.scalar_one()
    owner = User(email="owner@example.com", hashed_password="x", is_active=True)
    db_session.add(owner)
    await db_session.flush()
    subscription = await db_session.execute(
        select(UserSubscription).where(UserSubscription.user_id == test_user.id)
    )
    # Someone else owns and pays; the caller only reads.
    subscription.scalar_one().user_id = owner.id
    membership.role = MemberRole.VIEWER.value
    db_session.add(
        Member(
            organization_id=membership.organization_id,
            user_id=owner.id,
            role=MemberRole.OWNER.value,
        )
    )
    await db_session.commit()
    client, url = paid_authenticated_async_client, f"{API}/resources/{ids['orphan']}"

    changed = await client.patch(url, json={"status": "ignored"})
    deleted = await client.delete(url)
    read = await client.get(url)

    assert (changed.status_code, deleted.status_code) == (403, 403)
    assert changed.json()["detail"] == "Your role cannot change resources."
    assert (read.status_code, read.json()["status"]) == (200, "active")


async def test_the_assistant_does_not_quote_details_the_organization_did_not_buy(
    paid_authenticated_async_client: AsyncClient,
    db_session: AsyncSession,
    test_user: User,
    ids: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A member's own paid plan opens the chat, not the organization's data."""
    built: list[uuid.UUID] = []

    async def build_context(db: AsyncSession, organization_id: uuid.UUID) -> None:
        built.append(organization_id)
        raise RuntimeError("context requested")

    monkeypatch.setattr(chat_service, "build_organization_context", build_context)
    client = paid_authenticated_async_client
    created = await client.post(f"{API}/chat/conversations", json={"title": "Costs"})
    assert created.status_code == 201
    url = f"{API}/chat/conversations/{created.json()['id']}/messages"
    result = await db_session.execute(select(Member).where(Member.user_id == test_user.id))
    membership = result.scalar_one()

    # Owner with a paid plan: the request gets as far as the context.
    with pytest.raises(RuntimeError, match="context requested"):
        await client.post(url, json={"content": "Which resources?"})
    assert len(built) == 1

    membership.role = MemberRole.VIEWER.value
    await db_session.commit()
    refused = await client.post(url, json={"content": "Which resources?"})

    assert refused.status_code == 402
    assert len(built) == 1
