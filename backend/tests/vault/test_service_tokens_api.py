"""Routes of the token vault: who may do what, and nothing ever comes back."""

import logging
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.no_echo import NoEchoRoute
from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.security import create_access_token
from app.domain.enums import MemberRole, TokenService
from app.main import app
from app.models.organization import AuditLog, Member
from app.models.subscription_plan import SubscriptionPlan
from app.models.user_subscription import UserSubscription
from app.models.vault import ServiceToken
from app.vault.service import add_token
from tests.factories import Tenant, make_tenant

URL = "/api/v1/service-tokens"
TOKEN = "xoxb-very-secret-value-4f2a"
OTHER = "xoxb-other-secret-value-9c1d"
BODY = {"service": "openai", "token": TOKEN}
CALLS = [
    ("GET", "", None),
    ("POST", "", BODY),
    ("PUT", "/{id}", {"token": OTHER}),
    ("DELETE", "/{id}", None),
]


def auth(tenant: Tenant) -> dict[str, str]:
    token = create_access_token(
        data={"sub": str(tenant.user.id)}, expires_delta=timedelta(minutes=5)
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def vault(key_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limiter, "enabled", False)


async def paying(db: AsyncSession, email: str, plan: SubscriptionPlan) -> Tenant:
    tenant = await make_tenant(db, email)
    db.add(
        UserSubscription(
            user_id=tenant.user.id,
            plan_id=plan.id,
            status="active",
            current_period_start=datetime.utcnow(),
            scans_used_this_month=0,
            last_scan_reset_at=datetime.utcnow(),
        )
    )
    await db.commit()
    return tenant


@pytest.fixture
async def owner(db_session: AsyncSession, pro_subscription_plan: SubscriptionPlan) -> Tenant:
    return await paying(db_session, "owner@example.com", pro_subscription_plan)


@pytest.fixture
async def intruder(db_session: AsyncSession, pro_subscription_plan: SubscriptionPlan) -> Tenant:
    return await paying(db_session, "intruder@example.com", pro_subscription_plan)


@pytest.fixture
async def token_id(async_client: AsyncClient, owner: Tenant) -> str:
    response = await async_client.post(URL, json=BODY, headers=auth(owner))
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


async def test_add_list_replace_revoke(
    async_client: AsyncClient,
    db_session: AsyncSession,
    owner: Tenant,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    headers, user_id = auth(owner), str(owner.user.id)
    added = await async_client.post(URL, json=BODY, headers=headers)
    item = f"{URL}/{added.json()['id']}"
    twice = await async_client.post(URL, json=BODY, headers=headers)
    replaced = await async_client.put(item, json={"token": OTHER}, headers=headers)
    listed = await async_client.get(URL, headers=headers)
    revoked = await async_client.delete(item, headers=headers)
    empty = await async_client.get(URL, headers=headers)

    answers = [added, twice, replaced, listed, revoked, empty]
    assert [answer.status_code for answer in answers] == [201, 409, 200, 200, 204, 200]
    assert added.json()["last_four"] == "4f2a"
    assert twice.json() == {"detail": "already_connected"}
    assert replaced.json()["last_four"] == "9c1d"
    assert replaced.json()["rotated_at"] is not None
    assert listed.json()["services"] == ["openai", "anthropic"]
    assert listed.json()["tokens"] == [replaced.json()]
    assert empty.json()["tokens"] == []
    seen = caplog.text + "".join(answer.text for answer in answers)
    assert TOKEN not in seen
    assert OTHER not in seen
    entries = (await db_session.execute(select(AuditLog))).scalars().all()
    assert {entry.action for entry in entries} == {
        "service_token.added",
        "service_token.rotated",
        "service_token.revoked",
    }
    assert {entry.actor for entry in entries} == {user_id}


@pytest.mark.parametrize(
    "body",
    [
        {"token": TOKEN},
        {"service": "unknown", "token": TOKEN},
        {"service": "openai", "token": [TOKEN]},
        {"service": "openai", "token": TOKEN, "extra": TOKEN},
        {"service": "openai", "token": f"{TOKEN} {TOKEN}"},
        TOKEN,
    ],
)
async def test_a_refused_value_is_not_sent_back(
    async_client: AsyncClient, owner: Tenant, body: object
) -> None:
    response = await async_client.post(URL, json=body, headers=auth(owner))

    assert response.status_code == 422
    assert TOKEN not in response.text


async def test_broken_json_is_not_sent_back(async_client: AsyncClient, owner: Tenant) -> None:
    headers = {**auth(owner), "Content-Type": "application/json"}
    response = await async_client.post(URL, content=f'{{"token": "{TOKEN}"', headers=headers)

    assert response.status_code == 422
    assert TOKEN not in response.text


@pytest.mark.parametrize(("method", "body"), [("PUT", {"token": OTHER}), ("DELETE", None)])
async def test_another_organization_gets_the_answer_of_a_missing_token(
    async_client: AsyncClient,
    db_session: AsyncSession,
    intruder: Tenant,
    token_id: str,
    method: str,
    body: dict[str, str] | None,
) -> None:
    before = (await db_session.execute(select(ServiceToken.ciphertext))).scalar_one()
    headers = auth(intruder)
    foreign = await async_client.request(method, f"{URL}/{token_id}", json=body, headers=headers)
    missing = await async_client.request(
        method, f"{URL}/{uuid.uuid4()}", json=body, headers=headers
    )

    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    assert (await db_session.execute(select(ServiceToken.ciphertext))).scalar_one() == before


async def test_another_organization_lists_and_adds_its_own_only(
    async_client: AsyncClient, intruder: Tenant, token_id: str
) -> None:
    listed = await async_client.get(URL, headers=auth(intruder))
    added = await async_client.post(URL, json=BODY, headers=auth(intruder))

    assert listed.json()["tokens"] == []
    assert added.status_code == 201
    assert added.json()["id"] != token_id


async def test_after_the_subscription_ends_a_token_can_only_be_taken_back(
    async_client: AsyncClient, db_session: AsyncSession, owner: Tenant, token_id: str
) -> None:
    await db_session.execute(delete(UserSubscription))
    await db_session.commit()
    headers = auth(owner)
    item = f"{URL}/{token_id}"
    new = {"service": "anthropic", "token": OTHER}

    listed = await async_client.get(URL, headers=headers)
    assert listed.status_code == 200
    assert listed.json()["can_write"] is False
    assert (await async_client.post(URL, json=new, headers=headers)).status_code == 403
    replaced = await async_client.put(item, json={"token": OTHER}, headers=headers)
    assert replaced.status_code == 403
    assert (await async_client.delete(item, headers=headers)).status_code == 204


@pytest.mark.parametrize(("method", "path", "body"), CALLS)
async def test_a_viewer_cannot_do_anything(
    async_client: AsyncClient,
    db_session: AsyncSession,
    owner: Tenant,
    token_id: str,
    method: str,
    path: str,
    body: dict[str, str] | None,
) -> None:
    for role, refused in ((MemberRole.VIEWER, True), (MemberRole.ADMIN, False)):
        await db_session.execute(
            update(Member).where(Member.user_id == owner.user.id).values(role=role.value)
        )
        await db_session.commit()
        url = URL + path.format(id=token_id)
        response = await async_client.request(method, url, json=body, headers=auth(owner))
        assert ("Your role cannot" in response.text) is refused
        assert response.status_code == 403 or not refused


@pytest.mark.parametrize(("method", "path", "body"), CALLS)
async def test_a_demo_organization_holds_no_token(
    async_client: AsyncClient,
    db_session: AsyncSession,
    owner: Tenant,
    method: str,
    path: str,
    body: dict[str, str] | None,
) -> None:
    await db_session.delete(owner.account)  # real accounts cannot belong to a demo
    await db_session.flush()
    owner.organization.is_demo = True
    await db_session.commit()

    url = URL + path.format(id=uuid.uuid4())
    response = await async_client.request(method, url, json=body, headers=auth(owner))
    assert response.status_code == 409


async def test_without_the_master_key_only_writes_stop(
    async_client: AsyncClient, owner: Tenant, token_id: str, key_file: Path
) -> None:
    key_file.unlink()
    headers = auth(owner)
    item = f"{URL}/{token_id}"

    assert (await async_client.get(URL, headers=headers)).status_code == 200
    replaced = await async_client.put(item, json={"token": OTHER}, headers=headers)
    assert (replaced.status_code, replaced.json()) == (503, {"detail": "vault_unavailable"})
    assert (await async_client.delete(item, headers=headers)).status_code == 204


async def test_a_closed_service_accepts_no_new_token(
    async_client: AsyncClient, monkeypatch: pytest.MonkeyPatch, owner: Tenant
) -> None:
    assert type(settings).model_fields["ENABLED_TOKEN_SERVICES"].default == ""
    monkeypatch.setattr(settings, "ENABLED_TOKEN_SERVICES", "")

    response = await async_client.post(URL, json=BODY, headers=auth(owner))
    assert (response.status_code, response.json()) == (409, {"detail": "service_closed"})


def test_every_route_hides_what_it_receives() -> None:
    routes = [r for r in app.routes if isinstance(r, APIRoute) and r.path.startswith(URL)]

    assert len(routes) == len(CALLS)
    assert all(isinstance(route, NoEchoRoute) for route in routes)


@pytest.mark.parametrize("service", ["slack", "teams"])
async def test_a_chat_secret_is_out_of_reach_here(
    async_client: AsyncClient, db_session: AsyncSession, owner: Tenant, service: str
) -> None:
    """It would skip the checks on the address and the capability of the plan."""
    headers = auth(owner)
    added = await async_client.post(URL, json={**BODY, "service": service}, headers=headers)
    assert (added.status_code, added.json()) == (409, {"detail": "service_closed"})

    row = await add_token(
        db_session,
        owner.organization.id,
        TokenService(service),
        SecretStr(TOKEN),
        user_id=owner.user.id,
        slot="channel",
    )
    await db_session.commit()
    item = f"{URL}/{row.id}"
    replaced = await async_client.put(item, json={"token": OTHER}, headers=headers)
    listed = await async_client.get(URL, headers=headers)
    assert replaced.status_code == 404
    assert (await async_client.delete(item, headers=headers)).status_code == 404
    assert listed.json()["tokens"] == []
