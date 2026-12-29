"""A new email address counts once proven. Otherwise anyone could claim the
address found in a tag and receive its alerts."""

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.email_change import REQUEST_LIMIT
from app.core.rate_limit import limiter
from app.core.security import create_access_token, get_password_hash, verify_password
from app.domain.findings_service import utcnow
from app.models.user import User
from app.notifications.channels.email import EmailChannel
from app.notifications.content import Message
from app.notifications.tokens import EMAIL_CHANGE_VALID_FOR, email_change_token
from tests.factories import Tenant, make_tenant

API = "/api/v1/auth/me"
PASSWORD = "Current123!"


@pytest.fixture(autouse=True)
def no_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limiter, "enabled", False)


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Message]]:
    messages: list[tuple[str, Message]] = []

    async def send(_: EmailChannel, address: str, message: Message) -> None:
        messages.append((address, message))

    monkeypatch.setattr(EmailChannel, "send", send)
    return messages


@pytest.fixture
async def tenant(db_session: AsyncSession) -> Tenant:
    tenant = await make_tenant(db_session, "old@example.com")
    tenant.user.full_name = "<a href='https://evil.example'>Click</a>"
    tenant.user.hashed_password = get_password_hash(PASSWORD)
    await db_session.commit()
    return tenant


async def post(client: AsyncClient, user: User | None, path: str, body: dict[str, str]) -> Response:
    if path == "/email":
        body = {"current_password": PASSWORD, **body}
    headers = {}
    if user is not None:
        token = create_access_token({"sub": str(user.id)}, timedelta(minutes=5))
        headers = {"Authorization": f"Bearer {token}"}
    return await client.post(API + path, json=body, headers=headers)


def token_of(message: Message) -> str:
    return parse_qs(urlparse(message.button_url).query)["token"][0]


async def test_the_address_changes_after_the_link_and_the_old_one_is_told(
    async_client: AsyncClient,
    db_session: AsyncSession,
    tenant: Tenant,
    sent: list[tuple[str, Message]],
) -> None:
    asked = await post(async_client, tenant.user, "/email", {"email": "new+a@example.com"})

    assert asked.status_code == 202
    [(address, message)] = sent
    assert address == "new+a@example.com"
    assert "old@example.com" in message.intro
    # Free text typed by the user never reaches an address that is not proven.
    assert "evil" not in str(message)
    token = token_of(message)
    assert token not in asked.text
    await db_session.refresh(tenant.user)
    assert tenant.user.email == "old@example.com"

    tenant.user.password_reset_token = "reset-sent-to-the-old-address"
    tenant.user.password_reset_token_expires_at = utcnow() + timedelta(hours=1)
    await db_session.commit()

    # Without a session, the link does nothing.
    assert (await post(async_client, None, "/email/confirm", {"token": token})).status_code == 403
    body = {"token": token}
    assert (await post(async_client, tenant.user, "/email/confirm", body)).status_code == 204
    await db_session.refresh(tenant.user)
    assert (tenant.user.email, tenant.user.pending_email) == ("new+a@example.com", None)
    assert tenant.user.password_reset_token is None
    assert [a for a, _ in sent] == ["new+a@example.com", "old@example.com"]
    # Once only.
    assert (await post(async_client, tenant.user, "/email/confirm", body)).status_code == 400


async def test_a_link_proves_only_its_own_address_and_account(
    async_client: AsyncClient,
    db_session: AsyncSession,
    tenant: Tenant,
    sent: list[tuple[str, Message]],
) -> None:
    other = await make_tenant(db_session, "other@example.com")
    await post(async_client, tenant.user, "/email", {"email": "mine@example.com"})
    # The target changes after the first link was received.
    await post(async_client, tenant.user, "/email", {"email": "victim@example.com"})
    first, second = (token_of(message) for _, message in sent)
    expired = email_change_token(
        tenant.user.id,
        "victim@example.com",
        utcnow() - EMAIL_CHANGE_VALID_FOR - timedelta(minutes=1),
    )

    for user, token in (
        (tenant.user, first),
        (other.user, second),
        (tenant.user, expired),
        (tenant.user, second.replace("victim", "wictim")),
    ):
        answer = await post(async_client, user, "/email/confirm", {"token": token})
        assert answer.status_code == 400
    await db_session.refresh(tenant.user)
    assert tenant.user.email == "old@example.com"


async def test_an_address_taken_meanwhile_stays_with_its_owner(
    async_client: AsyncClient,
    db_session: AsyncSession,
    tenant: Tenant,
    sent: list[tuple[str, Message]],
) -> None:
    await post(async_client, tenant.user, "/email", {"email": "new@example.com"})
    user = tenant.user
    owner = await make_tenant(db_session, "new@example.com")
    assert (
        await post(async_client, user, "/email", {"email": "new@example.com"})
    ).status_code == 400

    user_id = user.id
    answer = await post(async_client, user, "/email/confirm", {"token": token_of(sent[0][1])})

    assert answer.status_code == 400
    kept = await db_session.get_one(User, user_id, populate_existing=True)
    assert kept.email == "old@example.com"
    await db_session.refresh(owner.user)
    assert owner.user.email == "new@example.com"


async def test_a_stolen_session_is_not_enough(
    async_client: AsyncClient,
    db_session: AsyncSession,
    tenant: Tenant,
    sent: list[tuple[str, Message]],
) -> None:
    wrong = {"email": "thief@example.com", "current_password": "guess"}
    assert (await post(async_client, tenant.user, "/email", wrong)).status_code == 400
    # The profile route is no way around: neither the address nor the password.
    token = create_access_token({"sub": str(tenant.user.id)}, timedelta(minutes=5))
    headers = {"Authorization": f"Bearer {token}"}
    for body in ({"email": "thief@example.com"}, {"password": "Thief12345!"}):
        assert (await async_client.patch(API, json=body, headers=headers)).status_code == 400

    await db_session.refresh(tenant.user)
    assert (tenant.user.email, tenant.user.pending_email) == ("old@example.com", None)
    assert verify_password(PASSWORD, tenant.user.hashed_password or "")

    # Signs in with Google: no password to check, so no change here.
    tenant.user.hashed_password = None
    await db_session.commit()
    answer = await post(async_client, tenant.user, "/email", {"email": "new@example.com"})
    assert answer.status_code == 400
    assert sent == []


async def test_requests_are_limited_per_account(
    async_client: AsyncClient,
    tenant: Tenant,
    sent: list[tuple[str, Message]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(limiter, "enabled", True)
    allowed = int(REQUEST_LIMIT.split("/")[0])

    codes = [
        (
            await post(async_client, tenant.user, "/email", {"email": f"n{n}@example.com"})
        ).status_code
        for n in range(allowed + 1)
    ]

    assert codes == [202] * allowed + [429]
    assert len(sent) == allowed
