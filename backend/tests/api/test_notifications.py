"""Alert settings through the API: isolation, roles, plan, consent, audit."""

from datetime import timedelta

import pytest
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import limiter
from app.core.security import create_access_token
from app.crud import user as user_crud
from app.domain.findings_service import utcnow
from app.models.notification import NotificationRecipient, NotificationRule
from app.models.organization import AuditLog
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.notifications.events import EventType
from app.notifications.recipients import MAX_CONFIRMATIONS_PER_DAY
from app.notifications.tokens import confirmation_token, unsubscribe_token
from tests.factories import Tenant
from tests.notifications.helpers import add_member, deliveries, demo_tenant, found, paid_tenant

API = "/api/v1/notifications"
RULE = {"match": "payments", "address": "Pay@Partner.example"}


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limiter, "enabled", False)


@pytest.fixture
async def tenant(db_session: AsyncSession) -> Tenant:
    return await paid_tenant(db_session, "owner@example.com")


class Caller:
    def __init__(self, client: AsyncClient, user: User) -> None:
        token = create_access_token({"sub": str(user.id)}, timedelta(minutes=5))
        self.client, self.headers = client, {"Authorization": f"Bearer {token}"}

    async def __call__(self, method: str, path: str, **kwargs: object) -> Response:
        return await self.client.request(method, API + path, headers=self.headers, **kwargs)


async def audit_actions(db: AsyncSession) -> list[str]:
    result = await db.execute(select(AuditLog.action).where(AuditLog.action.like("notification%")))
    return sorted(result.scalars().all())


async def test_another_organization_sees_and_touches_nothing(
    async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
) -> None:
    owner = Caller(async_client, tenant.user)
    intruder = Caller(async_client, (await paid_tenant(db_session, "intruder@example.com")).user)
    await found(db_session, tenant, "team-secret")
    rule_id = (await owner("POST", "/rules", json=RULE)).json()["id"]

    seen = await intruder("GET", "/settings")
    refused = [
        await intruder("DELETE", f"/rules/{rule_id}"),
        await intruder("POST", f"/rules/{rule_id}/resend"),
    ]
    changed = await intruder("PATCH", "/preferences", json={"weekly_digest": False})
    # The same rule in another organization is another rule, asked for again.
    own = await intruder("POST", "/rules", json=RULE)

    assert seen.json()["rules"] == [] and seen.json()["known_owners"] == []
    assert [r.status_code for r in refused] == [404, 404]
    assert changed.status_code == 200
    assert (own.status_code, own.json()["status"]) == (201, "pending")
    mine = (await owner("GET", "/settings")).json()
    assert mine["known_owners"] == ["team-secret"]
    assert mine["preferences"]["weekly_digest"] is True
    assert [r["id"] for r in mine["rules"]] == [rule_id]


async def test_rule_lifecycle_is_audited(
    async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
) -> None:
    call = Caller(async_client, tenant.user)
    created = await call("POST", "/rules", json=RULE)
    assert created.status_code == 201
    assert created.json() | {"id": None} == {
        "id": None,
        "match": "payments",
        "address": "pay@partner.example",
        "status": "pending",
        "is_member": False,
    }
    for body, code in ((RULE, "duplicate_rule"), (RULE | {"match": "  "}, "invalid")):
        refused = await call("POST", "/rules", json=body)
        assert (refused.status_code, refused.json()["detail"]) == (422, code)
    rule_id = created.json()["id"]
    # Just asked: not twice in an hour.
    assert (await call("POST", f"/rules/{rule_id}/resend")).status_code == 429

    recipient = (
        await db_session.execute(
            select(NotificationRecipient).where(NotificationRecipient.address.is_not(None))
        )
    ).scalar_one()
    token = confirmation_token(recipient.id, utcnow())
    assert (await async_client.post(f"{API}/confirm", json={"token": token})).status_code == 204
    assert (await call("GET", "/settings")).json()["rules"][0]["status"] == "active"
    assert (await call("POST", f"/rules/{rule_id}/resend")).status_code == 422

    assert (await call("DELETE", f"/rules/{rule_id}")).status_code == 204
    assert (await db_session.execute(select(NotificationRule))).first() is None
    assert await audit_actions(db_session) == [
        "notification_recipient.confirmation_sent",
        "notification_recipient.confirmed",
        "notification_rule.created",
        "notification_rule.deleted",
    ]
    entry = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.action == "notification_rule.created")
        )
    ).scalar_one()
    assert entry.actor == str(tenant.user.id)
    assert entry.organization_id == tenant.organization.id
    assert entry.details == {
        "match": "payments",
        "channel": "email",
        "address": "pay@partner.example",
    }


async def test_a_refusal_is_kept(
    async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
) -> None:
    call = Caller(async_client, tenant.user)
    rule_id = (await call("POST", "/rules", json=RULE)).json()["id"]
    recipient = (
        await db_session.execute(
            select(NotificationRecipient).where(NotificationRecipient.address.is_not(None))
        )
    ).scalar_one()
    token = unsubscribe_token(recipient.id, EventType.NEW_FINDINGS)

    answer = await async_client.post(
        f"{API}/unsubscribe", json={"token": token, "everything": True}
    )

    assert answer.json() == {"event": "new_findings", "everything": True}
    assert (await call("GET", "/settings")).json()["rules"][0]["status"] == "declined"
    assert (await call("DELETE", f"/rules/{rule_id}")).status_code == 204
    again = await call("POST", "/rules", json=RULE)
    assert again.status_code == 422
    assert again.json()["detail"] == "address_declined"


async def test_strangers_are_not_flooded(
    async_client: AsyncClient, tenant: Tenant, db_session: AsyncSession
) -> None:
    call = Caller(async_client, tenant.user)
    for n in range(MAX_CONFIRMATIONS_PER_DAY):
        body = {"match": "x", "address": f"a{n}@partner.example"}
        created = await call("POST", "/rules", json=body)
        assert created.status_code == 201
        # Deleting does not reset the limit.
        await call("DELETE", f"/rules/{created.json()['id']}")

    assert (await call("POST", "/rules", json=RULE)).status_code == 429
    assert (await db_session.execute(select(NotificationRule))).first() is None


async def test_viewers_only_choose_for_themselves(
    async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
) -> None:
    viewer = Caller(async_client, await add_member(db_session, tenant, "viewer@example.com"))
    owner = Caller(async_client, tenant.user)
    rule_id = (await owner("POST", "/rules", json=RULE)).json()["id"]

    assert (await viewer("GET", "/settings")).json()["can_edit_rules"] is False
    assert (await viewer("POST", "/rules", json=RULE)).status_code == 403
    assert (await viewer("DELETE", f"/rules/{rule_id}")).status_code == 403
    assert (await viewer("POST", f"/rules/{rule_id}/resend")).status_code == 403
    changed = await viewer("PATCH", "/preferences", json={"new_findings": False, "locale": "fr"})
    assert changed.json() == {
        "new_findings": False,
        "snooze_expired": True,
        "weekly_digest": True,
        "locale": "fr",
    }
    assert (await owner("GET", "/settings")).json()["preferences"]["new_findings"] is True


async def test_free_plan(
    async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
) -> None:
    call = Caller(async_client, tenant.user)
    rule_id = (await call("POST", "/rules", json=RULE)).json()["id"]
    await found(db_session, tenant, "team-hidden")
    (await db_session.execute(select(UserSubscription))).scalar_one().status = "canceled"
    await db_session.commit()

    settings = await call("GET", "/settings")

    assert settings.json()["available"] is False
    assert "team-hidden" not in settings.text
    assert (await call("POST", "/rules", json=RULE)).status_code == 403
    assert (await call("POST", f"/rules/{rule_id}/resend")).status_code == 403
    # An address can always be withdrawn.
    assert (await call("DELETE", f"/rules/{rule_id}")).status_code == 204


async def test_a_demo_organization_writes_to_nobody(
    async_client: AsyncClient, db_session: AsyncSession
) -> None:
    demo = await demo_tenant(db_session)

    response = await Caller(async_client, demo.user)("POST", "/rules", json=RULE)

    assert response.status_code == 409
    assert await deliveries(db_session) == []


async def test_links_need_no_session_and_answer_only_to_post(
    async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
) -> None:
    call = Caller(async_client, tenant.user)
    await call("GET", "/settings")
    recipient = (await db_session.execute(select(NotificationRecipient))).scalar_one()
    token = unsubscribe_token(recipient.id, EventType.WEEKLY_DIGEST)
    url = f"{API}/unsubscribe/one-click?token={token}"

    assert (await async_client.get(url)).status_code == 405
    # What a mail client sends (RFC 8058).
    one_click = await async_client.post(url, data={"List-Unsubscribe": "One-Click"})

    assert one_click.status_code == 204
    preferences = (await call("GET", "/settings")).json()["preferences"]
    assert (preferences["weekly_digest"], preferences["new_findings"]) == (False, True)
    for path, body in (
        ("/confirm", {"token": token}),
        ("/unsubscribe", {"token": token[:-1] + ("0" if token[-1] != "0" else "1")}),
        ("/unsubscribe", {"token": "x"}),
    ):
        assert (await async_client.post(API + path, json=body)).status_code == 400


async def test_a_new_email_address_counts_once_proven(
    async_client: AsyncClient,
    db_session: AsyncSession,
    tenant: Tenant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Otherwise anyone could claim the address found in a tag."""
    sent: list[dict[str, str]] = []
    monkeypatch.setattr(
        "app.services.email_service.send_verification_email",
        lambda **kwargs: sent.append(kwargs) or True,
    )
    call = Caller(async_client, tenant.user)

    response = await async_client.patch(
        "/api/v1/auth/me",
        json={"email": "new@example.com", "full_name": "New Name"},
        headers=call.headers,
    )

    assert (response.json()["email"], response.json()["full_name"]) == (
        "owner@example.com",
        "New Name",
    )
    assert response.json()["email_verified"] is True
    assert sent[0]["email"] == "new@example.com"
    # The link is not something the caller can read in the answer.
    assert sent[0]["verification_token"] not in response.text

    user = await user_crud.get_user_by_verification_token(db_session, sent[0]["verification_token"])
    assert user is not None
    await user_crud.verify_user_email(db_session, user)
    assert (user.email, user.pending_email) == ("new@example.com", None)
