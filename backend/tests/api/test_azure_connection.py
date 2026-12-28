"""V1-10: Azure connection by consent. No customer secret is ever stored."""

import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import azure_connection
from app.core.config import settings
from app.core.database import Base
from app.core.rate_limit import limiter
from app.core.security import create_access_token, credential_encryption, get_password_hash
from app.models.cloud_account import CloudAccount
from app.models.organization import AuditLog
from app.models.scan import Scan
from app.models.user import User
from app.providers import azure_session
from app.providers.azure_session import role_id
from app.schemas.cloud_account import CloudAccountCreate
from tests.azure_fakes import (
    PRINCIPAL,
    SUBSCRIPTION,
    TENANT,
    TOKEN_MARKER,
    FakeAzure,
    FakeCredential,
)
from tests.factories import create_account, tenant_for

START_URL = "/api/v1/accounts/azure/app"
CONSENT_URL = "/api/v1/accounts/azure/consent"
CERTIFICATE_MARKER = "MARKER-certificate-private-key"


@pytest.fixture
def azure(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> FakeAzure:
    """Azure open and configured, answered by a pretend Microsoft."""
    certificate = tmp_path / "cutcosts.pem"
    certificate.write_text(CERTIFICATE_MARKER)
    monkeypatch.setattr(limiter, "enabled", False)
    monkeypatch.setattr(settings, "ENABLED_PROVIDERS", "aws,azure")
    monkeypatch.setattr(settings, "CUTCOSTS_AZURE_CLIENT_ID", "cutcosts-app-id")
    monkeypatch.setattr(settings, "CUTCOSTS_AZURE_CERTIFICATE_PATH", str(certificate))
    monkeypatch.setattr(azure_session, "app_credential", FakeCredential)
    fake = FakeAzure()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        azure_session.httpx,
        "AsyncClient",
        lambda **_: real_client(transport=httpx.MockTransport(fake.handler)),
    )
    return fake


async def start(client: AsyncClient, **extra: Any) -> dict[str, Any]:
    response = await client.post(
        START_URL, json={"subscription_id": SUBSCRIPTION, "account_name": "Prod", **extra}
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


def state_of(body: dict[str, Any]) -> str:
    return parse_qs(urlsplit(body["consent_url"]).query)["state"][0]


async def consent(client: AsyncClient, body: dict[str, Any], **kwargs: Any) -> httpx.Response:
    return await client.post(
        CONSENT_URL, json={"tenant": TENANT, "state": state_of(body)}, **kwargs
    )


async def verify(client: AsyncClient, body: dict[str, Any], **kwargs: Any) -> httpx.Response:
    return await client.post(f"/api/v1/accounts/{body['account']['id']}/azure/verify", **kwargs)


async def stored(db: AsyncSession) -> CloudAccount:
    account = (await db.execute(select(CloudAccount))).scalar_one()
    await db.refresh(account)
    return account


async def actions(db: AsyncSession) -> list[str]:
    rows = (await db.execute(select(AuditLog).order_by(AuditLog.at))).scalars()
    return [row.action for row in rows]


async def other_user_headers(db: AsyncSession) -> dict[str, str]:
    user = User(
        email="other@example.com",
        hashed_password=get_password_hash("Other123!@#"),
        is_active=True,
        email_verified=True,
    )
    db.add(user)
    await db.commit()
    token = create_access_token(data={"sub": str(user.id)}, expires_delta=timedelta(minutes=30))
    return {"Authorization": f"Bearer {token}"}


async def everything_stored(db: AsyncSession) -> str:
    """Every value of every table, read without the ORM."""
    values: list[str] = []
    for table in Base.metadata.sorted_tables:
        for row in (await db.execute(table.select())).all():
            values.extend(
                value.decode("latin-1") if isinstance(value, bytes) else str(value) for value in row
            )
    return "\n".join(values)


class TestNoCustomerSecret:
    async def test_nothing_secret_reaches_the_database(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        # A client that sends a secret anyway: it is dropped, not kept.
        body = await start(
            authenticated_async_client,
            client_secret="MARKER-client-secret",
            azure_client_secret="MARKER-client-secret",
        )
        assert (await consent(authenticated_async_client, body)).status_code == 200
        # Both outcomes of the verification write to the audit trail.
        assert (await verify(authenticated_async_client, body)).status_code == 400
        azure.deploy(str((await stored(db_session)).external_id))
        assert (await verify(authenticated_async_client, body)).status_code == 200

        content = await everything_stored(db_session)
        token = FakeCredential(TENANT).token
        assert SUBSCRIPTION in content and TENANT in content  # the sweep does read the rows
        for secret in ("MARKER-client-secret", TOKEN_MARKER, CERTIFICATE_MARKER, token):
            assert secret not in content
        assert "eyJ" not in content  # no token of any kind
        assert (await stored(db_session)).credentials_encrypted is None

    async def test_database_refuses_a_secret(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        await start(authenticated_async_client)
        account = await stored(db_session)
        account.credentials_encrypted = b"not allowed"
        with pytest.raises(IntegrityError):
            await db_session.commit()
        await db_session.rollback()

    async def test_patch_with_a_secret_is_refused(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        response = await authenticated_async_client.patch(
            f"/api/v1/accounts/{body['account']['id']}",
            json={
                "azure_tenant_id": TENANT,
                "azure_client_id": PRINCIPAL,
                "azure_client_secret": "MARKER-client-secret",
                "azure_subscription_id": SUBSCRIPTION,
            },
        )
        assert response.status_code == 400
        assert (await stored(db_session)).credentials_encrypted is None

    async def test_the_old_form_takes_no_azure_secret_even_when_azure_is_open(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = {
            "provider": "azure",
            "account_name": "Prod",
            "account_identifier": SUBSCRIPTION,
            "azure_tenant_id": TENANT,
            "azure_client_id": PRINCIPAL,
            "azure_client_secret": "MARKER-client-secret",
            "azure_subscription_id": SUBSCRIPTION,
        }
        for url in ("/api/v1/accounts/", "/api/v1/accounts/validate-credentials"):
            response = await authenticated_async_client.post(url, json=body)
            assert response.status_code == 400
            assert "consent" in response.json()["detail"]
        assert (await db_session.execute(select(CloudAccount))).first() is None


class TestClosed:
    async def test_azure_is_closed_by_default(
        self, authenticated_async_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(limiter, "enabled", False)
        assert "azure" not in type(settings).model_fields["ENABLED_PROVIDERS"].default
        response = await authenticated_async_client.post(
            START_URL, json={"subscription_id": SUBSCRIPTION, "account_name": "Prod"}
        )
        assert response.status_code == 403

    async def test_every_step_closes_with_azure(
        self,
        azure: FakeAzure,
        authenticated_async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        body = await start(authenticated_async_client)
        link = template_path((await consent(authenticated_async_client, body)).json())
        monkeypatch.setattr(settings, "ENABLED_PROVIDERS", "aws")

        assert (await consent(authenticated_async_client, body)).status_code == 403
        assert (await verify(authenticated_async_client, body)).status_code == 403
        assert (await authenticated_async_client.get(link)).status_code == 404

    async def test_says_when_the_application_is_not_configured(
        self,
        azure: FakeAzure,
        authenticated_async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "CUTCOSTS_AZURE_CLIENT_ID", "")
        response = await authenticated_async_client.post(
            START_URL, json={"subscription_id": SUBSCRIPTION, "account_name": "Prod"}
        )
        assert response.status_code == 503


def template_path(body: dict[str, Any]) -> str:
    link = unquote(body["deploy_url"].split("/uri/", 1)[1])
    return urlsplit(link).path


class TestFlow:
    async def test_connects_and_leaves_a_trail(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        assert body["account"]["connection_status"] == "pending"
        assert body["deploy_url"] is None
        assert body["consent_url"].startswith(
            f"https://login.microsoftonline.com/{TENANT}/v2.0/adminconsent?"
        )

        accepted = (await consent(authenticated_async_client, body)).json()
        portal, _, template = accepted["deploy_url"].partition("/uri/")
        assert portal == "https://portal.azure.com/#create/Microsoft.Template"
        assert unquote(template).startswith(f"{settings.FRONTEND_URL}/api/v1/azure/role-template/")
        code = str((await stored(db_session)).external_id)
        azure.deploy(code)
        response = await verify(authenticated_async_client, body)

        assert response.status_code == 200, response.text
        assert response.json()["connection_status"] == "connected"
        assert response.json()["scheduled_scan_enabled"] is True
        assert await actions(db_session) == [
            "cloud_account.consent_requested",
            "cloud_account.consent_received",
            "cloud_account.connected",
        ]
        last = (await db_session.execute(select(AuditLog).order_by(AuditLog.at.desc()))).scalars()
        assert "seconds_since_start" in (last.first().details or {})  # type: ignore[union-attr]

    async def test_template_is_filled_for_this_account_and_readable_by_the_portal(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        path = template_path((await consent(authenticated_async_client, body)).json())
        code = str((await stored(db_session)).external_id)

        response = await authenticated_async_client.get(path, headers={"Authorization": ""})

        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == "https://portal.azure.com"
        parameters = response.json()["parameters"]
        assert parameters["principalId"]["defaultValue"] == PRINCIPAL
        assert parameters["connectionCode"]["defaultValue"] == code
        assert parameters["roleId"]["defaultValue"] == role_id(code)

    async def test_template_link_expires(
        self,
        azure: FakeAzure,
        authenticated_async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(azure_connection, "TEMPLATE_LIFETIME", timedelta(seconds=-1))
        body = await start(authenticated_async_client)
        path = template_path((await consent(authenticated_async_client, body)).json())
        assert (await authenticated_async_client.get(path)).status_code == 404

    async def test_starting_again_keeps_the_same_code(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        await start(authenticated_async_client)
        code = (await stored(db_session)).external_id
        await start(authenticated_async_client)
        assert (await stored(db_session)).external_id == code

    async def test_connected_subscription_cannot_start_again(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        await consent(authenticated_async_client, body)
        azure.deploy(str((await stored(db_session)).external_id))
        await verify(authenticated_async_client, body)

        again = await authenticated_async_client.post(
            START_URL, json={"subscription_id": SUBSCRIPTION, "account_name": "Again"}
        )
        assert again.status_code == 409
        assert (await consent(authenticated_async_client, body)).status_code == 409

    async def test_verify_before_consent_is_refused(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient
    ) -> None:
        body = await start(authenticated_async_client)
        azure.calls.clear()
        assert (await verify(authenticated_async_client, body)).status_code == 400
        assert azure.calls == []


class TestSubscription:
    async def test_a_tenant_id_is_refused_before_anything_is_stored(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        response = await authenticated_async_client.post(
            START_URL, json={"subscription_id": TENANT, "account_name": "Prod"}
        )
        assert response.status_code == 404
        assert "not the Tenant ID" in response.json()["detail"]
        assert (await db_session.execute(select(CloudAccount))).first() is None

    async def test_an_azure_outage_stores_nothing(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        azure.anonymous_status = 503
        response = await authenticated_async_client.post(
            START_URL, json={"subscription_id": SUBSCRIPTION, "account_name": "Prod"}
        )
        assert response.status_code == 502
        assert (await db_session.execute(select(CloudAccount))).first() is None

    async def test_an_account_started_before_the_tenant_was_known_can_resume(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        await start(authenticated_async_client)
        account = await stored(db_session)
        account.azure_tenant_id = None
        await db_session.commit()

        assert TENANT in (await start(authenticated_async_client))["consent_url"]

    async def test_a_consent_from_another_tenant_is_refused(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        response = await authenticated_async_client.post(
            CONSENT_URL, json={"tenant": PRINCIPAL, "state": state_of(body)}
        )
        assert response.status_code == 400
        assert (await stored(db_session)).azure_principal_id is None


class TestState:
    async def test_changed_or_expired_state_is_refused(
        self,
        azure: FakeAzure,
        authenticated_async_client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        body = await start(authenticated_async_client)
        for state in ("nonsense", state_of(body)[:-3] + "abc"):
            response = await authenticated_async_client.post(
                CONSENT_URL, json={"tenant": TENANT, "state": state}
            )
            assert response.status_code == 400
        monkeypatch.setattr(azure_connection, "CONSENT_LIFETIME", timedelta(seconds=-1))
        expired = await start(authenticated_async_client)
        assert (await consent(authenticated_async_client, expired)).status_code == 400

    async def test_a_session_token_is_not_a_state(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient
    ) -> None:
        await start(authenticated_async_client)
        session = authenticated_async_client.headers["Authorization"].split()[1]
        response = await authenticated_async_client.post(
            CONSENT_URL, json={"tenant": TENANT, "state": session}
        )
        assert response.status_code == 400

    async def test_a_state_is_not_a_session_token(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient
    ) -> None:
        body = await start(authenticated_async_client)
        response = await authenticated_async_client.get(
            "/api/v1/accounts/", headers={"Authorization": f"Bearer {state_of(body)}"}
        )
        assert response.status_code == 401


class TestIsolation:
    async def test_another_tenant_cannot_use_the_account(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        headers = await other_user_headers(db_session)
        azure.calls.clear()
        assert (await consent(authenticated_async_client, body, headers=headers)).status_code == 400
        assert (await verify(authenticated_async_client, body, headers=headers)).status_code == 404
        assert azure.calls == []

    async def test_declaring_the_subscription_of_someone_else_gives_nothing(
        self, azure: FakeAzure, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        """The owner is connected: the same application can already read it."""
        mine = await start(authenticated_async_client)
        await consent(authenticated_async_client, mine)
        azure.deploy(str((await stored(db_session)).external_id))
        assert (await verify(authenticated_async_client, mine)).status_code == 200

        headers = await other_user_headers(db_session)
        response = await authenticated_async_client.post(
            START_URL,
            json={"subscription_id": SUBSCRIPTION, "account_name": "Theirs"},
            headers=headers,
        )
        theirs = response.json()
        assert (
            await consent(authenticated_async_client, theirs, headers=headers)
        ).status_code == 200
        refused = await verify(authenticated_async_client, theirs, headers=headers)

        assert refused.status_code == 400
        assert "code" in refused.json()["detail"]


OLD_SECRET = "MARKER-old-client-secret"


async def legacy_account(db: AsyncSession, user: User, identifier: str = SUBSCRIPTION) -> str:
    """An account connected by secret before Azure was frozen, with one scan."""
    account = await create_account(
        db,
        user,
        CloudAccountCreate(
            provider="azure",
            account_name="Old",
            account_identifier=identifier,
            azure_tenant_id=TENANT,
            azure_client_id=PRINCIPAL,
            azure_client_secret=OLD_SECRET,
            azure_subscription_id=SUBSCRIPTION,
            regions=["westeurope"],
        ),
    )
    db.add(Scan(cloud_account_id=account.id, status="completed"))
    await db.commit()
    return str(account.id)


def secret_of(account: CloudAccount) -> str:
    assert account.credentials_encrypted is not None
    return credential_encryption.decrypt(account.credentials_encrypted)


class TestReconnection:
    """An account connected by secret moves to the consent, then loses its secret."""

    async def test_keeps_the_account_and_erases_the_secret(
        self,
        azure: FakeAzure,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        client = authenticated_async_client
        account_id = await legacy_account(db_session, test_user, SUBSCRIPTION.upper())
        encrypted = (await stored(db_session)).credentials_encrypted

        body = await start(client)
        assert body["account"]["id"] == account_id
        template = template_path((await consent(client, body)).json())
        assert (await client.get(template)).status_code == 200
        azure.deploy(str((await stored(db_session)).external_id))
        response = await verify(client, body)

        assert response.status_code == 200, response.text
        account = await stored(db_session)
        assert account.connection_method == "app_consent"
        assert account.credentials_encrypted is None
        assert account.regions == ["westeurope"]
        assert (await db_session.execute(select(Scan))).scalar_one().cloud_account_id == account.id
        content = await everything_stored(db_session)
        assert encrypted is not None and encrypted.decode("latin-1") not in content
        assert OLD_SECRET not in content
        assert (await actions(db_session))[-2:] == [
            "cloud_account.secret_removed",
            "cloud_account.connected",
        ]

    async def test_the_old_connection_works_until_the_new_one_is_verified(
        self,
        azure: FakeAzure,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        client = authenticated_async_client
        await legacy_account(db_session, test_user)
        body = await start(client)
        await consent(client, body)
        code = (await stored(db_session)).external_id
        assert (await verify(client, body)).status_code == 400  # role not deployed

        account = await stored(db_session)
        assert account.connection_method == "legacy_keys"
        assert account.connection_status == "connected"
        assert account.scheduled_scan_enabled is True
        assert OLD_SECRET in secret_of(account)
        args = await azure_session.azure_provider_args(account)
        assert args["client_secret"] == OLD_SECRET
        # Starting again keeps the code: a role already deployed stays valid.
        await start(client)
        assert (await stored(db_session)).external_id == code

    async def test_a_full_plan_does_not_block_a_reconnection(
        self,
        azure: FakeAzure,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        async def full(*_: Any) -> None:
            raise HTTPException(403, "Cloud account limit exceeded")

        monkeypatch.setattr(azure_connection, "check_cloud_account_limit", full)
        await legacy_account(db_session, test_user)
        await start(authenticated_async_client)
        other = await authenticated_async_client.post(
            START_URL, json={"subscription_id": PRINCIPAL, "account_name": "New"}
        )
        assert other.status_code == 403

    async def test_another_customer_cannot_take_the_account(
        self,
        azure: FakeAzure,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        account_id = await legacy_account(db_session, test_user)
        headers = await other_user_headers(db_session)
        url = f"/api/v1/accounts/{account_id}/azure/verify"
        client = authenticated_async_client
        assert (await client.post(url, headers=headers)).status_code == 404
        theirs = await client.post(
            START_URL,
            json={"subscription_id": SUBSCRIPTION, "account_name": "Theirs"},
            headers=headers,
        )
        assert theirs.json()["account"]["id"] != account_id
        mine = await db_session.get(CloudAccount, uuid.UUID(account_id))
        assert mine is not None and OLD_SECRET in secret_of(mine)

    async def test_an_aws_account_cannot_be_verified_as_azure(
        self,
        azure: FakeAzure,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        tenant = await tenant_for(db_session, test_user)
        tenant.account.connection_method = "legacy_keys"
        await db_session.commit()
        url = f"/api/v1/accounts/{tenant.account.id}/azure/verify"
        assert (await authenticated_async_client.post(url)).status_code == 400
        assert azure.calls == []
