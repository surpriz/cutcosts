"""Slack and Teams channels, from the connection to the alert (V1-04)."""

import json
import logging
import uuid
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.routing import APIRoute
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.no_echo import NoEchoRoute
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.security import create_access_token
from app.crud.user import delete_user
from app.domain.enums import MemberRole
from app.domain.findings_service import utcnow
from app.main import app
from app.models.notification import ChatChannel, NotificationRecipient
from app.models.organization import AuditLog, Member
from app.models.subscription_plan import SubscriptionPlan
from app.models.user_subscription import UserSubscription
from app.models.vault import ServiceToken
from app.notifications import slack_app
from app.notifications.channels import http
from app.notifications.outbox import MAX_ATTEMPTS, RETRY_AFTER, deliver_due
from app.notifications.tokens import slack_state
from app.notifications.triggers import announce_new_findings, enqueue_weekly_digests
from tests.factories import Tenant
from tests.notifications.helpers import (
    NOW,
    FakeChannel,
    add_member,
    demo_tenant,
    found,
    paid_plan,
    paid_tenant,
)
from tests.vault.conftest import key_file  # noqa: F401 - fixture

API = "/api/v1/notifications/channels"
OWNER = "owner@example.com"
BOT_TOKEN = "xoxb-very-secret-bot-token"
TEAMS_URL = "https://prod-1.westeurope.logic.azure.com/workflows/a/invoke?sig=verysecretvalue"
TEAMS = {"name": "Cloud team", "url": TEAMS_URL}


class Outside:
    """Slack and Teams: every call is kept, and they answer what the test says."""

    def __init__(self) -> None:
        self.calls: list[httpx.Request] = []
        self.webhook_status = 200
        self.revoke: dict[str, object] = {"ok": True, "revoked": True}
        self.channel = "C1"
        self.scope = "incoming-webhook"
        self.team = "T1"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        url = str(request.url)
        if url == slack_app.ACCESS_URL:
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "access_token": BOT_TOKEN,
                    "scope": self.scope,
                    "team": {"id": self.team, "name": "Acme"},
                    "incoming_webhook": {
                        "url": f"https://hooks.slack.com/services/{self.team}/{self.channel}/secret",
                        "channel": f"#{self.channel.lower()}",
                        "channel_id": self.channel,
                    },
                },
            )
        if url == slack_app.REVOKE_URL:
            return httpx.Response(200, json=self.revoke)
        return httpx.Response(self.webhook_status)

    def to(self, part: str) -> list[httpx.Request]:
        return [call for call in self.calls if part in str(call.url)]


@pytest.fixture
def outside(monkeypatch: pytest.MonkeyPatch, key_file: Path) -> Iterator[Outside]:  # noqa: F811
    fake = Outside()

    def client() -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(fake), follow_redirects=False)

    monkeypatch.setattr(http, "client", client)
    monkeypatch.setattr(slack_app, "client", client)
    monkeypatch.setattr(settings, "SLACK_CLIENT_ID", "client-id")
    monkeypatch.setattr(settings, "SLACK_CLIENT_SECRET", "client-secret")
    monkeypatch.setattr(limiter, "enabled", False)
    yield fake


@pytest.fixture
async def tenant(db_session: AsyncSession, outside: Outside) -> Tenant:
    tenant = await paid_tenant(db_session, OWNER)
    await set_plan(db_session, chat=True)
    return tenant


async def set_plan(db: AsyncSession, *, chat: bool) -> None:
    await db.execute(update(SubscriptionPlan).values(has_chat_alerts=chat))
    await db.commit()


def auth(tenant: Tenant) -> dict[str, str]:
    token = create_access_token(
        data={"sub": str(tenant.user.id)}, expires_delta=timedelta(minutes=5)
    )
    return {"Authorization": f"Bearer {token}"}


async def add_slack(client: AsyncClient, tenant: Tenant) -> httpx.Response:
    state = slack_state(tenant.user.id, tenant.organization.id, utcnow())
    return await client.post(
        f"{API}/slack/finish", json={"code": "c0de", "state": state}, headers=auth(tenant)
    )


async def add_teams(client: AsyncClient, tenant: Tenant) -> str:
    created = await client.post(f"{API}/teams", json=TEAMS, headers=auth(tenant))
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


async def route_to(client: AsyncClient, tenant: Tenant, owner: str, channel_id: str) -> str:
    rule = await client.post(
        "/api/v1/notifications/rules",
        json={"match": owner, "channel_id": channel_id},
        headers=auth(tenant),
    )
    assert rule.status_code == 201, rule.text
    return str(rule.json()["id"])


async def deliver(db: AsyncSession, now=NOW) -> FakeChannel:  # type: ignore[no-untyped-def]
    """Slack and Teams through the real senders, email kept aside."""
    from app.notifications.channels import CHANNELS

    email = FakeChannel()
    await deliver_due(db, now, channels={**CHANNELS, "email": email})
    return email


async def secrets(db: AsyncSession) -> set[tuple[str, str]]:
    rows = await db.execute(select(ServiceToken.service, ServiceToken.slot))
    return set(rows.tuples().all())


class TestSlack:
    async def test_only_the_right_to_post_is_asked_for(
        self, async_client: AsyncClient, tenant: Tenant
    ) -> None:
        started = await async_client.post(f"{API}/slack/start", headers=auth(tenant))
        url = urlsplit(started.json()["url"])
        query = parse_qs(url.query)

        assert (url.netloc, url.path) == ("slack.com", "/oauth/v2/authorize")
        assert query["scope"] == ["incoming-webhook"]
        assert "user_scope" not in query

    async def test_connecting_stores_the_secrets_in_the_vault_only(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.DEBUG)
        created = await add_slack(async_client, tenant)
        channel_id = created.json()["id"]

        assert created.status_code == 201
        assert created.json()["name"] == "#c1"
        assert created.json()["workspace_name"] == "Acme"
        assert created.json()["preferences"]["weekly_digest"] is False
        assert await secrets(db_session) == {("slack", channel_id), ("slack", "workspace:T1")}
        audit = (await db_session.execute(select(AuditLog.details))).scalars().all()
        listed = await async_client.get(API, headers=auth(tenant))
        written = created.text + listed.text + caplog.text + json.dumps(audit)
        assert "hooks.slack.com" not in written
        assert BOT_TOKEN not in written
        assert "client-secret" not in written

    async def test_connecting_the_same_channel_again_keeps_its_rules(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        first = (await add_slack(async_client, tenant)).json()["id"]
        await route_to(async_client, tenant, "payments", first)
        await db_session.execute(update(ChatChannel).values(status="broken"))
        await db_session.commit()
        again = await add_slack(async_client, tenant)

        assert (again.json()["id"], again.json()["status"]) == (first, "connected")
        settings_page = await async_client.get(
            "/api/v1/notifications/settings", headers=auth(tenant)
        )
        (rule,) = settings_page.json()["rules"]
        assert (rule["address"], rule["channel"], rule["status"]) == (
            "#c1 (Acme)",
            "slack",
            "active",
        )

    @pytest.mark.parametrize("who", ["other user", "other organization", "expired", "altered"])
    async def test_a_state_made_for_someone_else_is_refused(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        outside: Outside,
        who: str,
    ) -> None:
        user, organization, now = tenant.user.id, tenant.organization.id, utcnow()
        state = {
            "other user": slack_state(uuid.uuid4(), organization, now),
            "other organization": slack_state(user, uuid.uuid4(), now),
            "expired": slack_state(user, organization, now - timedelta(minutes=11)),
            "altered": slack_state(user, organization, now)[:-1] + "x",
        }[who]
        refused = await async_client.post(
            f"{API}/slack/finish", json={"code": "c0de", "state": state}, headers=auth(tenant)
        )

        assert (refused.status_code, refused.json()["detail"]) == (400, "slack_expired")
        assert outside.calls == []

    async def test_a_token_that_can_do_more_is_not_kept(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        outside.scope = "incoming-webhook,channels:history"
        refused = await add_slack(async_client, tenant)

        assert (refused.status_code, refused.json()["detail"]) == (502, "slack_scope")
        assert await secrets(db_session) == set()

    async def test_without_the_vault_key_the_new_token_is_given_back(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        outside: Outside,
        key_file: Path,  # noqa: F811
    ) -> None:
        key_file.unlink()
        headers = auth(tenant)
        refused = await add_slack(async_client, tenant)

        assert (refused.status_code, refused.json()["detail"]) == (503, "vault_unavailable")
        assert len(outside.to("auth.revoke")) == 1
        assert (await async_client.get(API, headers=headers)).json()["channels"] == []

    async def test_the_last_channel_revokes_the_token(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        first = (await add_slack(async_client, tenant)).json()["id"]
        outside.channel = "C2"
        second = (await add_slack(async_client, tenant)).json()["id"]

        one = await async_client.delete(f"{API}/{first}", headers=auth(tenant))
        assert one.json() == {"revoked": False}
        assert outside.to("auth.revoke") == []
        assert await secrets(db_session) == {("slack", second), ("slack", "workspace:T1")}

        last = await async_client.delete(f"{API}/{second}", headers=auth(tenant))
        assert last.json() == {"revoked": True}
        (call,) = outside.to("auth.revoke")
        assert call.headers["Authorization"] == f"Bearer {BOT_TOKEN}"
        assert BOT_TOKEN not in str(call.url)
        assert await secrets(db_session) == set()

    @pytest.mark.parametrize(
        ("answer", "revoked"),
        [({"ok": False, "error": "token_revoked"}, True), ({"ok": False, "error": "fatal"}, False)],
    )
    async def test_the_token_is_erased_whatever_slack_answers(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        outside: Outside,
        answer: dict[str, object],
        revoked: bool,
    ) -> None:
        outside.revoke = answer
        channel = (await add_slack(async_client, tenant)).json()["id"]
        gone = await async_client.delete(f"{API}/{channel}", headers=auth(tenant))

        assert gone.json() == {"revoked": revoked}
        assert await secrets(db_session) == set()

    async def test_a_shared_workspace_is_revoked_by_the_last_organization(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        """Slack gives both the same token: one must not cut the other."""
        other = await paid_tenant(db_session, "other@example.com")
        mine = (await add_slack(async_client, tenant)).json()["id"]
        theirs = (await add_slack(async_client, other)).json()["id"]

        first = await async_client.delete(f"{API}/{mine}", headers=auth(tenant))
        assert first.json() == {"revoked": False}
        assert outside.to("auth.revoke") == []
        assert await secrets(db_session) == {("slack", theirs), ("slack", "workspace:T1")}

        last = await async_client.delete(f"{API}/{theirs}", headers=auth(other))
        assert last.json() == {"revoked": True}
        assert len(outside.to("auth.revoke")) == 1

    async def test_a_failed_connection_does_not_cut_another_organization(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        outside: Outside,
        key_file: Path,  # noqa: F811
    ) -> None:
        other = await paid_tenant(db_session, "other@example.com")
        assert (await add_slack(async_client, other)).status_code == 201
        key_file.unlink()
        assert (await add_slack(async_client, tenant)).status_code == 503
        assert outside.to("auth.revoke") == []

    @pytest.mark.parametrize("shared", [False, True])
    @pytest.mark.parametrize("answer", [{"ok": True, "revoked": True}, {"ok": False}])
    async def test_deleting_the_organization_gives_the_access_back(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        outside: Outside,
        shared: bool,
        answer: dict[str, object],
    ) -> None:
        outside.revoke = answer
        await add_slack(async_client, tenant)
        if shared:
            other = await paid_tenant(db_session, "other@example.com")
            await add_slack(async_client, other)
        await delete_user(db_session, tenant.user)

        assert len(outside.to("auth.revoke")) == (0 if shared else 1)
        assert len(await secrets(db_session)) == (2 if shared else 0)


class TestTeams:
    async def test_the_address_is_tried_before_it_is_stored(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        outside.webhook_status = 404
        refused = await async_client.post(f"{API}/teams", json=TEAMS, headers=auth(tenant))
        assert (refused.status_code, refused.json()["detail"]) == (502, "channel_gone")
        assert await secrets(db_session) == set()

        outside.webhook_status = 202
        channel = await add_teams(async_client, tenant)
        assert await secrets(db_session) == {("teams", channel)}

    @pytest.mark.parametrize(
        ("url", "code"),
        [
            ("https://evil.example/?sig=verysecretvalue", "teams_address"),
            ("https://acme.webhook.office.com/verysecretvalue", "teams_retired"),
        ],
    )
    async def test_a_foreign_address_is_refused_and_not_sent_back(
        self, async_client: AsyncClient, tenant: Tenant, outside: Outside, url: str, code: str
    ) -> None:
        body, headers = {**TEAMS, "url": url}, auth(tenant)
        refused = await async_client.post(f"{API}/teams", json=body, headers=headers)
        invalid = await async_client.post(
            f"{API}/teams", json={**body, "extra": 1}, headers=headers
        )

        assert (refused.status_code, refused.json()) == (422, {"detail": code})
        assert invalid.status_code == 422
        assert "verysecretvalue" not in refused.text + invalid.text
        assert outside.calls == []

    async def test_disconnecting_does_not_pretend_to_revoke(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        channel = await add_teams(async_client, tenant)
        gone = await async_client.delete(f"{API}/{channel}", headers=auth(tenant))

        assert gone.json() == {"revoked": False}
        assert await secrets(db_session) == set()


class TestAlerts:
    async def test_a_channel_only_gets_the_owners_it_was_given(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        channel = await add_teams(async_client, tenant)
        await route_to(async_client, tenant, "payments", channel)
        outside.calls.clear()
        chosen, _ = await found(db_session, tenant, "payments", "somebody else")
        await announce_new_findings(db_session, tenant.account, NOW)
        email = await deliver(db_session)

        (call,) = outside.calls
        body = call.content.decode()
        assert email.addresses == [OWNER]
        assert f"/dashboard/findings?finding={chosen.id}" in body

    async def test_the_message_holds_no_identifier_and_no_fix(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        outside.channel = "C9"
        channel = (await add_slack(async_client, tenant)).json()["id"]
        await route_to(async_client, tenant, "payments", channel)
        (finding,) = await found(db_session, tenant, "payments", start=12345678)
        await announce_new_findings(db_session, tenant.account, NOW)
        await deliver(db_session)

        (call,) = outside.to("hooks.slack.com")
        body = json.loads(call.content)
        text = json.dumps(body, ensure_ascii=False)
        assert "bucket-12345678" not in text
        assert "…5678" in text
        assert "Critical" in text
        assert "aws " not in text
        assert finding.fix_guidance["cli"] not in text

    async def test_no_rule_means_nothing_in_the_channel(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        await add_teams(async_client, tenant)
        outside.calls.clear()
        await found(db_session, tenant, "payments", "")
        await announce_new_findings(db_session, tenant.account, NOW)
        await enqueue_weekly_digests(db_session, NOW)

        assert (await deliver(db_session)).addresses == [OWNER, OWNER]
        assert outside.calls == []

    async def test_a_rule_for_a_member_adds_the_channel(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        await add_member(db_session, tenant, "dev@example.com")
        channel = await add_teams(async_client, tenant)
        await route_to(async_client, tenant, "dev@example.com", channel)
        outside.calls.clear()
        await found(db_session, tenant, "dev@example.com")
        await announce_new_findings(db_session, tenant.account, NOW)

        assert (await deliver(db_session)).addresses == ["dev@example.com"]
        assert len(outside.calls) == 1

    async def test_a_withdrawn_address_sends_the_alert_to_the_owners(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        channel = await add_teams(async_client, tenant)
        await route_to(async_client, tenant, "payments", channel)
        await found(db_session, tenant, "payments")
        await announce_new_findings(db_session, tenant.account, NOW)
        outside.webhook_status = 404
        outside.calls.clear()

        assert (await deliver(db_session)).addresses == [OWNER]
        assert len(outside.calls) == 1
        listed = await async_client.get(API, headers=auth(tenant))
        assert listed.json()["channels"][0]["status"] == "broken"

        # The next ones do not even try, until a test passes.
        await found(db_session, tenant, "payments", start=5)
        await announce_new_findings(db_session, tenant.account, NOW)
        assert (await deliver(db_session)).addresses == [OWNER]
        assert len(outside.calls) == 1
        outside.webhook_status = 200
        tested = await async_client.post(f"{API}/{channel}/test", headers=auth(tenant))
        assert tested.status_code == 204
        listed = await async_client.get(API, headers=auth(tenant))
        assert listed.json()["channels"][0]["status"] == "connected"

    async def test_a_channel_down_for_hours_ends_with_the_owners(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        channel = await add_teams(async_client, tenant)
        await route_to(async_client, tenant, "payments", channel)
        await found(db_session, tenant, "payments")
        await announce_new_findings(db_session, tenant.account, NOW)
        outside.webhook_status = 500
        now, addresses = NOW, []
        for attempt in range(MAX_ATTEMPTS):
            addresses += (await deliver(db_session, now)).addresses
            now += RETRY_AFTER[min(attempt, len(RETRY_AFTER) - 1)]

        assert addresses == [OWNER]

    @pytest.mark.parametrize("why", ["downgrade", "disconnected"])
    async def test_a_waiting_alert_is_not_lost(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        outside: Outside,
        why: str,
    ) -> None:
        channel = await add_teams(async_client, tenant)
        await route_to(async_client, tenant, "payments", channel)
        await found(db_session, tenant, "payments")
        await announce_new_findings(db_session, tenant.account, NOW)
        await db_session.commit()
        outside.calls.clear()
        if why == "downgrade":
            await set_plan(db_session, chat=False)
        else:
            await async_client.delete(f"{API}/{channel}", headers=auth(tenant))

        # The clock of the route is the real one: later than NOW is enough.
        assert (await deliver(db_session, max(NOW, utcnow()))).addresses == [OWNER]
        assert outside.calls == []

    async def test_someone_else_already_told_is_not_told_twice(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant, outside: Outside
    ) -> None:
        await add_member(db_session, tenant, "dev@example.com")
        channel = await add_teams(async_client, tenant)
        await route_to(async_client, tenant, "dev@example.com", channel)
        await found(db_session, tenant, "dev@example.com")
        await announce_new_findings(db_session, tenant.account, NOW)
        outside.webhook_status = 404

        assert (await deliver(db_session)).addresses == ["dev@example.com"]


CALLS = [
    ("POST", "/slack/start", None),
    ("POST", "/slack/finish", {"code": "c", "state": "s"}),
    ("POST", "/teams", TEAMS),
    ("POST", "/{id}/test", None),
    ("PATCH", "/{id}", {"weekly_digest": True}),
    ("DELETE", "/{id}", None),
]
WITHOUT_THE_PLAN = {"PATCH", "DELETE"}


class TestAccess:
    def test_no_plan_has_the_capability_by_default(self) -> None:
        column = SubscriptionPlan.__table__.c.has_chat_alerts
        assert column.default.arg is False
        assert column.nullable is False

    @pytest.mark.parametrize("plan", ["none", "starter"])
    @pytest.mark.parametrize(("method", "path", "body"), CALLS)
    async def test_without_the_capability_one_can_only_leave(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        method: str,
        path: str,
        body: dict[str, object] | None,
        plan: str,
    ) -> None:
        channel = await add_teams(async_client, tenant)
        await set_plan(db_session, chat=False)
        if plan == "none":
            await db_session.execute(update(UserSubscription).values(status="canceled"))
            await db_session.commit()
        url = API + path.format(id=channel)
        response = await async_client.request(method, url, json=body, headers=auth(tenant))
        listed = await async_client.get(API, headers=auth(tenant))

        assert (response.status_code == 403) is (method not in WITHOUT_THE_PLAN)
        assert listed.json()["available"] is False

    async def test_starter_cannot_route_to_a_channel(
        self, async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        channel = await add_teams(async_client, tenant)
        await set_plan(db_session, chat=False)
        refused = await async_client.post(
            "/api/v1/notifications/rules",
            json={"match": "payments", "channel_id": channel},
            headers=auth(tenant),
        )
        assert (refused.status_code, refused.json()["detail"]) == (403, "plan_without_chat")

    @pytest.mark.parametrize(
        ("method", "path", "body"), [call for call in CALLS if "{id}" in call[1]]
    )
    async def test_another_organization_sees_a_missing_channel(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        method: str,
        path: str,
        body: dict[str, object] | None,
    ) -> None:
        channel = await add_teams(async_client, tenant)
        intruder = await paid_tenant(db_session, "intruder@example.com")
        headers = auth(intruder)
        foreign = await async_client.request(
            method, API + path.format(id=channel), json=body, headers=headers
        )
        missing = await async_client.request(
            method, API + path.format(id=uuid.uuid4()), json=body, headers=headers
        )

        assert (foreign.status_code, foreign.json()) == (missing.status_code, missing.json())
        assert foreign.status_code == 404
        assert (await async_client.get(API, headers=headers)).json()["channels"] == []
        routed = await async_client.post(
            "/api/v1/notifications/rules",
            json={"match": "payments", "channel_id": channel},
            headers=headers,
        )
        assert routed.status_code == 404
        assert len(await secrets(db_session)) == 1

    @pytest.mark.parametrize(("method", "path", "body"), CALLS)
    async def test_a_viewer_changes_nothing(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        tenant: Tenant,
        method: str,
        path: str,
        body: dict[str, object] | None,
    ) -> None:
        channel = await add_teams(async_client, tenant)
        await db_session.execute(update(Member).values(role=MemberRole.VIEWER.value))
        await db_session.commit()
        url = API + path.format(id=channel)
        response = await async_client.request(method, url, json=body, headers=auth(tenant))

        assert response.status_code == 403
        assert "Your role" in response.text

    async def test_a_demo_connects_nothing(
        self, async_client: AsyncClient, db_session: AsyncSession, outside: Outside
    ) -> None:
        demo = await demo_tenant(db_session)
        await paid_plan(db_session)
        await set_plan(db_session, chat=True)
        refused = await async_client.post(f"{API}/teams", json=TEAMS, headers=auth(demo))
        listed = await async_client.get(API, headers=auth(demo))

        assert refused.status_code == 409
        assert (listed.json()["available"], listed.json()["can_edit"]) == (False, False)
        assert outside.calls == []

    async def test_a_closed_service_cannot_be_connected(
        self, async_client: AsyncClient, tenant: Tenant, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "SLACK_CLIENT_SECRET", "")
        listed = await async_client.get(API, headers=auth(tenant))
        slack = await async_client.post(f"{API}/slack/start", headers=auth(tenant))
        assert listed.json()["services"] == ["teams"]
        assert slack.status_code == 409

        monkeypatch.setattr(settings, "ENABLED_TOKEN_SERVICES", "")
        teams = await async_client.post(f"{API}/teams", json=TEAMS, headers=auth(tenant))
        assert (teams.status_code, teams.json()["detail"]) == (409, "service_closed")

    def test_every_route_hides_what_it_receives(self) -> None:
        routes = [r for r in app.routes if isinstance(r, APIRoute) and r.path.startswith(API)]
        assert len(routes) == len(CALLS) + 1
        assert all(isinstance(route, NoEchoRoute) for route in routes)


async def test_preferences_of_a_channel(
    async_client: AsyncClient, db_session: AsyncSession, tenant: Tenant
) -> None:
    channel = await add_teams(async_client, tenant)
    changed = await async_client.patch(
        f"{API}/{channel}", json={"weekly_digest": True, "locale": "fr"}, headers=auth(tenant)
    )
    assert changed.json()["preferences"] == {
        "new_findings": True,
        "snooze_expired": True,
        "weekly_digest": True,
        "locale": "fr",
    }
    kinds = await db_session.execute(
        select(NotificationRecipient.wants_weekly_digest).where(
            NotificationRecipient.channel_id.is_not(None)
        )
    )
    assert kinds.scalar_one() is True
