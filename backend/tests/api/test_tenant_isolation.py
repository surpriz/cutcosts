"""Tenant isolation, endpoint by endpoint.

Two organizations: the second one gets a 404 on every resource of the first,
the same answer as for an id that does not exist, and its lists never show
the first one's data.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.security import create_access_token
from app.models.all_cloud_resource import AllCloudResource
from app.models.cloud_account import CloudAccount
from app.models.cloud_bill import CloudBill
from app.models.organization import Member
from app.models.orphan_resource import OrphanResource, ResourceStatus
from app.models.scan import Scan, ScanStatus, ScanType
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.services import chat_service
from tests.factories import Tenant, make_tenant


def auth(tenant: Tenant) -> dict[str, str]:
    token = create_access_token(
        data={"sub": str(tenant.user.id)}, expires_delta=timedelta(minutes=30)
    )
    return {"Authorization": f"Bearer {token}"}


@dataclass
class Pair:
    """``owner`` holds the data, ``intruder`` belongs to another organization."""

    owner: Tenant
    intruder: Tenant
    client: AsyncClient

    async def as_intruder(self, method: str, url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        return await self.client.request(method, url, headers=auth(self.intruder), **kwargs)

    async def as_owner(self, method: str, url: str, **kwargs: object):  # type: ignore[no-untyped-def]
        return await self.client.request(method, url, headers=auth(self.owner), **kwargs)


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests count answers, not requests per minute."""
    monkeypatch.setattr(limiter, "enabled", False)


@pytest.fixture
async def pair(
    db_session: AsyncSession,
    async_client: AsyncClient,
    pro_subscription_plan: SubscriptionPlan,
) -> Pair:
    owner = await make_tenant(db_session, "owner@example.com", "owner-prod")
    intruder = await make_tenant(db_session, "intruder@example.com", "intruder-prod")
    assert owner.organization.id != intruder.organization.id
    # Both pay, so the paywall never answers in place of the tenant check.
    for tenant in (owner, intruder):
        db_session.add(
            UserSubscription(
                user_id=tenant.user.id,
                plan_id=pro_subscription_plan.id,
                status="active",
                current_period_start=datetime.utcnow(),
                scans_used_this_month=0,
                last_scan_reset_at=datetime.utcnow(),
            )
        )
    await db_session.commit()
    return Pair(owner=owner, intruder=intruder, client=async_client)


class TestAccounts:
    async def test_list_shows_only_own_accounts(self, pair: Pair) -> None:
        response = await pair.as_intruder("GET", "/api/v1/accounts/")

        assert response.status_code == 200
        assert [a["id"] for a in response.json()] == [str(pair.intruder.account.id)]

    @pytest.mark.parametrize(
        ("method", "suffix", "body"),
        [
            ("GET", "", None),
            ("PATCH", "", {"account_name": "hijacked"}),
            ("DELETE", "", None),
            ("POST", "/validate", None),
        ],
    )
    async def test_foreign_account_is_not_found(
        self,
        pair: Pair,
        db_session: AsyncSession,
        method: str,
        suffix: str,
        body: dict[str, str] | None,
    ) -> None:
        foreign = await pair.as_intruder(
            method, f"/api/v1/accounts/{pair.owner.account.id}{suffix}", json=body
        )
        missing = await pair.as_intruder(
            method, f"/api/v1/accounts/{uuid.uuid4()}{suffix}", json=body
        )

        assert foreign.status_code == 404
        assert foreign.json() == missing.json()
        await db_session.refresh(pair.owner.account)
        assert pair.owner.account.account_name == "owner-prod"
        assert await db_session.get(CloudAccount, pair.owner.account.id) is not None


@pytest.fixture
async def owner_scan(db_session: AsyncSession, pair: Pair) -> Scan:
    scan = Scan(
        cloud_account_id=pair.owner.account.id,
        scan_type=ScanType.MANUAL.value,
        status=ScanStatus.COMPLETED.value,
        orphan_resources_found=3,
        estimated_monthly_waste=42.0,
    )
    db_session.add(scan)
    await db_session.commit()
    return scan


class TestScans:
    async def test_lists_and_summary_show_only_own_scans(
        self, pair: Pair, owner_scan: Scan
    ) -> None:
        scans = await pair.as_intruder("GET", "/api/v1/scans/")
        summary = await pair.as_intruder("GET", "/api/v1/scans/summary")

        assert scans.status_code == 200
        assert scans.json() == []
        assert summary.status_code == 200
        assert summary.json()["total_scans"] == 0
        assert summary.json()["total_monthly_waste"] == 0

        own = await pair.as_owner("GET", "/api/v1/scans/")
        assert [s["id"] for s in own.json()] == [str(owner_scan.id)]

    @pytest.mark.parametrize(
        ("method", "url"),
        [
            ("GET", "/api/v1/scans/{scan}"),
            ("GET", "/api/v1/scans/{scan}/progress"),
            ("DELETE", "/api/v1/scans/{scan}"),
        ],
    )
    async def test_foreign_scan_is_not_found(
        self,
        pair: Pair,
        owner_scan: Scan,
        db_session: AsyncSession,
        method: str,
        url: str,
    ) -> None:
        foreign = await pair.as_intruder(method, url.format(scan=owner_scan.id))
        missing = await pair.as_intruder(method, url.format(scan=uuid.uuid4()))

        assert foreign.status_code == 404
        assert foreign.json() == missing.json()
        assert await db_session.get(Scan, owner_scan.id) is not None

    @pytest.mark.parametrize(
        ("method", "url", "body"),
        [
            ("POST", "/api/v1/scans/", {"cloud_account_id": "{account}"}),
            ("POST", "/api/v1/scans/inventory", {"cloud_account_id": "{account}"}),
            ("GET", "/api/v1/scans/account/{account}", None),
            ("GET", "/api/v1/scans/summary?cloud_account_id={account}", None),
        ],
    )
    async def test_foreign_account_is_not_found(
        self,
        pair: Pair,
        owner_scan: Scan,
        method: str,
        url: str,
        body: dict[str, str] | None,
    ) -> None:
        def call(account_id: object):  # type: ignore[no-untyped-def]
            json = {k: v.format(account=account_id) for k, v in body.items()} if body else None
            return pair.as_intruder(method, url.format(account=account_id), json=json)

        foreign = await call(pair.owner.account.id)
        missing = await call(uuid.uuid4())

        assert foreign.status_code == 404
        assert foreign.json() == missing.json()

    async def test_delete_all_leaves_other_organization_alone(
        self, pair: Pair, owner_scan: Scan, db_session: AsyncSession
    ) -> None:
        response = await pair.as_intruder("DELETE", "/api/v1/scans/")

        assert response.status_code == 204
        assert await db_session.get(Scan, owner_scan.id) is not None


@pytest.fixture
async def owner_resource(db_session: AsyncSession, pair: Pair, owner_scan: Scan) -> OrphanResource:
    owner_scan.completed_at = datetime.utcnow()
    resource = OrphanResource(
        scan_id=owner_scan.id,
        cloud_account_id=pair.owner.account.id,
        resource_type="ebs_volume",
        resource_id="vol-owner",
        resource_name="owner-volume",
        region="eu-west-3",
        estimated_monthly_cost=25.0,
        status=ResourceStatus.ACTIVE.value,
    )
    db_session.add(resource)
    await db_session.commit()
    return resource


class TestResources:
    async def test_lists_show_only_own_resources(
        self, pair: Pair, owner_resource: OrphanResource
    ) -> None:
        listed = await pair.as_intruder("GET", "/api/v1/resources/")
        stats = await pair.as_intruder("GET", "/api/v1/resources/stats")
        top = await pair.as_intruder("GET", "/api/v1/resources/top-cost")

        assert listed.status_code == 200 and listed.json() == []
        assert stats.status_code == 200 and stats.json()["total_resources"] == 0
        assert top.status_code == 200 and top.json() == []

        own = await pair.as_owner("GET", "/api/v1/resources/")
        assert [r["id"] for r in own.json()] == [str(owner_resource.id)]

    @pytest.mark.parametrize(
        ("method", "body"),
        [("GET", None), ("PATCH", {"status": "ignored"}), ("DELETE", None)],
    )
    async def test_foreign_resource_is_not_found(
        self,
        pair: Pair,
        owner_resource: OrphanResource,
        db_session: AsyncSession,
        method: str,
        body: dict[str, str] | None,
    ) -> None:
        foreign = await pair.as_intruder(
            method, f"/api/v1/resources/{owner_resource.id}", json=body
        )
        missing = await pair.as_intruder(method, f"/api/v1/resources/{uuid.uuid4()}", json=body)

        assert foreign.status_code == 404
        assert foreign.json() == missing.json()
        await db_session.refresh(owner_resource)
        assert owner_resource.status == ResourceStatus.ACTIVE.value

    @pytest.mark.parametrize("path", ["/", "/stats", "/top-cost"])
    async def test_foreign_account_filter_is_not_found(
        self, pair: Pair, owner_resource: OrphanResource, path: str
    ) -> None:
        foreign = await pair.as_intruder(
            "GET", f"/api/v1/resources{path}?cloud_account_id={pair.owner.account.id}"
        )
        missing = await pair.as_intruder(
            "GET", f"/api/v1/resources{path}?cloud_account_id={uuid.uuid4()}"
        )

        assert foreign.status_code == 404
        assert foreign.json() == missing.json()


@pytest.fixture
async def owner_inventory(db_session: AsyncSession, pair: Pair) -> AllCloudResource:
    scan = Scan(
        cloud_account_id=pair.owner.account.id,
        scan_type=ScanType.INVENTORY.value,
        status=ScanStatus.COMPLETED.value,
    )
    db_session.add(scan)
    await db_session.flush()
    resource = AllCloudResource(
        cloud_account_id=pair.owner.account.id,
        scan_id=scan.id,
        resource_type="ec2_instance",
        resource_id="i-owner",
        region="eu-west-3",
        estimated_monthly_cost=500.0,
        currency="USD",
        utilization_status="low",
        is_optimizable=True,
        optimization_priority="high",
        optimization_score=80,
        potential_monthly_savings=200.0,
        is_orphan=False,
    )
    db_session.add(resource)
    await db_session.commit()
    return resource


class TestInventory:
    @pytest.mark.parametrize(
        "path",
        [
            "/stats",
            "/cost-breakdown",
            "/high-cost-resources",
            "/optimizable-resources",
            "/resources",
        ],
    )
    async def test_foreign_account_is_not_found(
        self, pair: Pair, owner_inventory: AllCloudResource, path: str
    ) -> None:
        foreign = await pair.as_intruder(
            "GET", f"/api/v1/inventory{path}?cloud_account_id={pair.owner.account.id}"
        )
        missing = await pair.as_intruder(
            "GET", f"/api/v1/inventory{path}?cloud_account_id={uuid.uuid4()}"
        )
        own = await pair.as_owner(
            "GET", f"/api/v1/inventory{path}?cloud_account_id={pair.owner.account.id}"
        )

        assert foreign.status_code == 404
        assert foreign.json() == missing.json()
        assert own.status_code == 200

    async def test_foreign_resource_is_not_found(
        self, pair: Pair, owner_inventory: AllCloudResource
    ) -> None:
        foreign = await pair.as_intruder("GET", f"/api/v1/inventory/resources/{owner_inventory.id}")
        missing = await pair.as_intruder("GET", f"/api/v1/inventory/resources/{uuid.uuid4()}")
        own = await pair.as_owner("GET", f"/api/v1/inventory/resources/{owner_inventory.id}")

        assert foreign.status_code == 404
        assert foreign.json() == missing.json()
        assert own.status_code == 200


class TestImpact:
    async def test_summary_counts_only_own_resources(
        self, pair: Pair, owner_resource: OrphanResource
    ) -> None:
        own = await pair.as_owner("GET", "/api/v1/impact/summary")
        foreign = await pair.as_intruder("GET", "/api/v1/impact/summary")

        assert own.status_code == 200
        assert own.json()["total_resources_detected"] == 1
        assert foreign.status_code == 200
        assert foreign.json()["total_resources_detected"] == 0
        assert foreign.json()["potential_monthly_savings"] == 0

    @pytest.mark.parametrize("path", ["/summary", "/timeline", "/achievements", "/quick-stats"])
    async def test_foreign_data_does_not_change_the_answer(
        self,
        pair: Pair,
        owner_resource: OrphanResource,
        owner_scan: Scan,
        db_session: AsyncSession,
        path: str,
    ) -> None:
        with_owner_data = await pair.as_intruder("GET", f"/api/v1/impact{path}")
        await db_session.delete(owner_scan)
        await db_session.commit()
        without_owner_data = await pair.as_intruder("GET", f"/api/v1/impact{path}")

        assert with_owner_data.status_code == 200
        assert with_owner_data.json() == without_owner_data.json()


RULE_TYPE = "ebs_volume_unattached"
CUSTOM_RULES = {"enabled": False, "min_age_days": 99}


@pytest.fixture
async def owner_rule(pair: Pair) -> None:
    response = await pair.as_owner(
        "PUT", f"/api/v1/detection-rules/{RULE_TYPE}", json={"rules": CUSTOM_RULES}
    )
    assert response.status_code == 200


class TestDetectionRules:
    async def test_reads_ignore_foreign_rules(self, pair: Pair, owner_rule: None) -> None:
        one = await pair.as_intruder("GET", f"/api/v1/detection-rules/{RULE_TYPE}")
        listed = await pair.as_intruder("GET", "/api/v1/detection-rules/")
        own = await pair.as_owner("GET", f"/api/v1/detection-rules/{RULE_TYPE}")

        assert own.json()["current_rules"] == CUSTOM_RULES
        assert one.status_code == 200
        assert one.json()["current_rules"] == one.json()["default_rules"]
        listed_rule = next(r for r in listed.json() if r["resource_type"] == RULE_TYPE)
        assert listed_rule["current_rules"] == listed_rule["default_rules"]

    @pytest.mark.parametrize(
        ("method", "url", "body"),
        [
            ("PUT", f"/api/v1/detection-rules/{RULE_TYPE}", {"rules": {"enabled": True}}),
            ("DELETE", f"/api/v1/detection-rules/{RULE_TYPE}", None),
            ("DELETE", "/api/v1/detection-rules/", None),
            ("POST", "/api/v1/detection-rules/grouped/bulk-update?family=ebs_volume", {}),
        ],
    )
    async def test_writes_leave_foreign_rules_alone(
        self,
        pair: Pair,
        owner_rule: None,
        method: str,
        url: str,
        body: dict[str, object] | None,
    ) -> None:
        response = await pair.as_intruder(method, url, json=body)
        own = await pair.as_owner("GET", f"/api/v1/detection-rules/{RULE_TYPE}")

        assert response.status_code < 300
        assert own.json()["current_rules"] == CUSTOM_RULES

    async def test_members_of_one_organization_share_rules(
        self, pair: Pair, owner_rule: None, db_session: AsyncSession
    ) -> None:
        colleague = User(email="colleague@example.com", hashed_password="x", is_active=True)
        db_session.add(colleague)
        await db_session.flush()
        db_session.add(
            Member(organization_id=pair.owner.organization.id, user_id=colleague.id, role="admin")
        )
        await db_session.commit()
        as_colleague = Tenant(
            user=colleague,
            organization=pair.owner.organization,
            client=pair.owner.client,
            account=pair.owner.account,
        )

        response = await pair.client.get(
            f"/api/v1/detection-rules/{RULE_TYPE}", headers=auth(as_colleague)
        )

        assert response.json()["current_rules"] == CUSTOM_RULES

    async def test_grouped_view_ignores_foreign_rules(self, pair: Pair, owner_rule: None) -> None:
        own = await pair.as_owner("GET", "/api/v1/detection-rules/grouped")
        foreign = await pair.as_intruder("GET", "/api/v1/detection-rules/grouped")

        assert own.status_code == foreign.status_code == 200
        assert any(family["is_customized"] for family in own.json())
        assert not any(family["is_customized"] for family in foreign.json())

    async def test_admin_reset_to_zero_stays_in_own_organization(
        self, pair: Pair, owner_rule: None, db_session: AsyncSession
    ) -> None:
        pair.intruder.user.is_superuser = True
        await db_session.commit()

        response = await pair.as_intruder("POST", "/api/v1/detection-rules/admin/set-all-to-zero")
        own = await pair.as_owner("GET", f"/api/v1/detection-rules/{RULE_TYPE}")
        theirs = await pair.as_intruder("GET", f"/api/v1/detection-rules/{RULE_TYPE}")

        assert response.status_code == 200
        assert own.json()["current_rules"] == CUSTOM_RULES
        assert theirs.json()["current_rules"]["min_age_days"] == 0


@pytest.fixture
async def owner_conversation(pair: Pair) -> str:
    response = await pair.as_owner("POST", "/api/v1/chat/conversations", json={"title": "Owner"})
    assert response.status_code == 201
    return str(response.json()["id"])


class TestChat:
    async def test_list_shows_only_own_conversations(
        self, pair: Pair, owner_conversation: str
    ) -> None:
        response = await pair.as_intruder("GET", "/api/v1/chat/conversations")

        assert response.status_code == 200
        assert response.json() == []

    @pytest.mark.parametrize(
        ("method", "suffix", "body"),
        [
            ("GET", "", None),
            ("PATCH", "", {"title": "hijacked"}),
            ("DELETE", "", None),
            ("POST", "/messages", {"content": "What does this account cost?"}),
        ],
    )
    async def test_foreign_conversation_is_not_found(
        self,
        pair: Pair,
        owner_conversation: str,
        method: str,
        suffix: str,
        body: dict[str, str] | None,
    ) -> None:
        base = "/api/v1/chat/conversations"
        foreign = await pair.as_intruder(method, f"{base}/{owner_conversation}{suffix}", json=body)
        missing = await pair.as_intruder(method, f"{base}/{uuid.uuid4()}{suffix}", json=body)
        own = await pair.as_owner("GET", f"{base}/{owner_conversation}")

        assert foreign.status_code == 404
        assert foreign.json() == missing.json()
        assert own.json()["title"] == "Owner"

    async def test_assistant_context_holds_only_own_data(
        self, pair: Pair, owner_resource: OrphanResource, db_session: AsyncSession
    ) -> None:
        own = await chat_service.build_organization_context(db_session, pair.owner.organization.id)
        foreign = await chat_service.build_organization_context(
            db_session, pair.intruder.organization.id
        )

        assert own.total_orphan_resources == 1
        assert foreign.total_orphan_resources == 0
        assert foreign.top_resources == []
        assert foreign.last_scan_date is None


class TestInventoryBill:
    async def test_the_bill_is_the_one_of_the_account(
        self, pair: Pair, db_session: AsyncSession
    ) -> None:
        for tenant, amount in ((pair.owner, "5451.10"), (pair.intruder, "12.00")):
            for month in (10, 11):
                db_session.add(
                    CloudBill(
                        organization_id=tenant.organization.id,
                        cloud_account_id=tenant.account.id,
                        month=date(2026, month, 1),
                        amount=Decimal(amount) if month == 11 else Decimal("1"),
                        currency="USD",
                        fetched_at=datetime.utcnow(),
                    )
                )
        await db_session.commit()

        url = f"/api/v1/inventory/stats?cloud_account_id={pair.owner.account.id}"
        bill = (await pair.as_owner("GET", url)).json()["last_bill"]
        assert (bill["month"], Decimal(bill["amount"]), bill["currency"]) == (
            "2026-11-01",
            Decimal("5451.10"),
            "USD",
        )
        assert (await pair.as_intruder("GET", url)).status_code == 404


class TestOnboarding:
    URL = "/api/v1/preferences/me/onboarding-status"

    async def test_counts_only_the_accounts_of_the_organization(
        self, pair: Pair, db_session: AsyncSession
    ) -> None:
        await db_session.delete(pair.intruder.account)
        await db_session.commit()

        assert (await pair.as_owner("GET", self.URL)).json()["account_count"] == 1
        body = (await pair.as_intruder("GET", self.URL)).json()
        assert (body["account_count"], body["should_show_onboarding"]) == (0, True)

    async def test_a_colleague_sees_the_accounts_of_the_organization(
        self, pair: Pair, db_session: AsyncSession
    ) -> None:
        colleague = await make_tenant(db_session, "colleague@example.com", "unused")
        await db_session.execute(delete(Member).where(Member.user_id == colleague.user.id))
        db_session.add(
            Member(
                organization_id=pair.owner.organization.id,
                user_id=colleague.user.id,
                role="viewer",
            )
        )
        await db_session.commit()

        response = await pair.client.get(self.URL, headers=auth(colleague))
        assert response.json()["account_count"] == 1


class TestDetectionDebug:
    """Superusers in development only, and still inside their own organization."""

    async def test_foreign_account_is_not_found(
        self, pair: Pair, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "DEBUG", True)
        pair.intruder.user.is_superuser = True
        await db_session.commit()

        response = await pair.as_intruder(
            "POST",
            "/api/v1/test/detect-resources",
            json={
                "account_id": str(pair.owner.account.id),
                "region": "eu-west-3",
                "resource_types": ["elastic_ip"],
            },
        )
        assert response.status_code == 404
