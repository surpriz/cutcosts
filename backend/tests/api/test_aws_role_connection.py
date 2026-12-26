"""V0-04: AWS connection by role. Nothing secret is ever stored for a role account."""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import create_access_token, get_password_hash
from app.models.cloud_account import CloudAccount
from app.models.organization import AuditLog
from app.models.user import User
from app.providers.aws_session import AWSRoleError

INIT_URL = "/api/v1/accounts/aws/role"
AWS_ID = "123456789012"
VERIFY_PATH = "app.api.v1.aws_connection.verify_role"


def verify_url(account_id: str) -> str:
    return f"/api/v1/accounts/{account_id}/aws/role/verify"


def update_url(account_id: str) -> str:
    return f"/api/v1/accounts/{account_id}/aws/role/update"


async def start(client: AsyncClient, aws_id: str = AWS_ID) -> dict:
    response = await client.post(INIT_URL, json={"aws_account_id": aws_id, "account_name": "Prod"})
    assert response.status_code == 201, response.text
    return response.json()


async def raw_secret_column(db: AsyncSession, account_id: str) -> object:
    """Read the column straight from the table, bypassing the ORM."""
    row = await db.execute(
        text("SELECT credentials_encrypted FROM cloud_accounts WHERE id = :id"),
        {"id": account_id.replace("-", "")},
    )
    values = row.scalars().all()
    if not values:  # Postgres stores the uuid with dashes
        row = await db.execute(
            text("SELECT credentials_encrypted FROM cloud_accounts WHERE id = :id"),
            {"id": account_id},
        )
        values = row.scalars().all()
    assert len(values) == 1
    return values[0]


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


class TestStart:
    async def test_creates_a_pending_role_account_without_any_secret(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)

        account = body["account"]
        assert account["connection_method"] == "role"
        assert account["connection_status"] == "pending"
        assert account["account_identifier"] == AWS_ID
        assert account["role_arn"] == f"arn:aws:iam::{AWS_ID}:role/CutCostsReadOnlyRole"
        assert len(body["external_id"]) >= 32
        assert await raw_secret_column(db_session, account["id"]) is None
        assert await actions(db_session) == ["cloud_account.role_issued"]

    async def test_launch_link_carries_the_external_id_and_principal(
        self, authenticated_async_client: AsyncClient, monkeypatch
    ) -> None:
        template = "https://bucket.s3.amazonaws.com/role.yaml"
        principal = "arn:aws:iam::111122223333:user/scanner"
        monkeypatch.setattr(settings, "AWS_ROLE_TEMPLATE_URL", template)
        monkeypatch.setattr(settings, "CUTCOSTS_AWS_PRINCIPAL_ARN", principal)

        body = await start(authenticated_async_client)

        url = body["launch_url"]
        assert url.startswith("https://eu-west-3.console.aws.amazon.com/cloudformation/")
        assert f"param_ExternalId={body['external_id']}" in url
        assert "arn%3Aaws%3Aiam%3A%3A111122223333%3Auser%2Fscanner" in url

    async def test_no_launch_link_until_the_template_is_published(
        self, authenticated_async_client: AsyncClient, monkeypatch
    ) -> None:
        monkeypatch.setattr(settings, "AWS_ROLE_TEMPLATE_URL", "")

        body = await start(authenticated_async_client)

        assert body["launch_url"] is None

    async def test_retry_while_pending_keeps_the_same_external_id(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        first = await start(authenticated_async_client)
        second = await start(authenticated_async_client)

        assert second["external_id"] == first["external_id"]
        assert second["account"]["id"] == first["account"]["id"]
        assert len((await db_session.execute(select(CloudAccount))).scalars().all()) == 1

    async def test_each_account_gets_its_own_external_id(
        self, authenticated_async_client: AsyncClient
    ) -> None:
        first = await start(authenticated_async_client, "111111111111")
        second = await start(authenticated_async_client, "222222222222")

        assert first["external_id"] != second["external_id"]

    async def test_account_id_must_have_12_digits(
        self, authenticated_async_client: AsyncClient
    ) -> None:
        response = await authenticated_async_client.post(
            INIT_URL, json={"aws_account_id": "12345", "account_name": "Prod"}
        )

        assert response.status_code == 422

    async def test_connected_account_cannot_be_started_again(
        self, authenticated_async_client: AsyncClient
    ) -> None:
        body = await start(authenticated_async_client)
        with patch(VERIFY_PATH, AsyncMock(return_value={"account_id": AWS_ID, "arn": "x"})):
            await authenticated_async_client.post(verify_url(body["account"]["id"]))

        response = await authenticated_async_client.post(
            INIT_URL, json={"aws_account_id": AWS_ID, "account_name": "Again"}
        )

        assert response.status_code == 409

    async def test_requires_authentication(self, async_client: AsyncClient) -> None:
        response = await async_client.post(
            INIT_URL, json={"aws_account_id": AWS_ID, "account_name": "Prod"}
        )

        assert response.status_code in (401, 403)


class TestVerify:
    async def test_success_connects_the_account_and_stores_no_secret(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        account_id = body["account"]["id"]
        mock = AsyncMock(return_value={"account_id": AWS_ID, "arn": "arn:aws:sts::x"})

        with patch(VERIFY_PATH, mock):
            response = await authenticated_async_client.post(verify_url(account_id))

        assert response.status_code == 200, response.text
        data = response.json()
        assert data["connection_status"] == "connected"
        assert data["scheduled_scan_enabled"] is True
        target = mock.await_args.args[0]
        assert target.external_id == body["external_id"]
        assert target.role_arn == body["account"]["role_arn"]
        assert await raw_secret_column(db_session, account_id) is None

        entries = (await db_session.execute(select(AuditLog).order_by(AuditLog.at))).scalars().all()
        assert [e.action for e in entries] == [
            "cloud_account.role_issued",
            "cloud_account.connected",
        ]
        assert "seconds_since_role_issued" in entries[1].details
        assert body["external_id"] not in str([e.details for e in entries])

    async def test_custom_role_arn_in_the_same_account_is_accepted(
        self, authenticated_async_client: AsyncClient
    ) -> None:
        body = await start(authenticated_async_client)
        arn = f"arn:aws:iam::{AWS_ID}:role/team/OtherName"

        with patch(VERIFY_PATH, AsyncMock(return_value={"account_id": AWS_ID, "arn": "x"})):
            response = await authenticated_async_client.post(
                verify_url(body["account"]["id"]), json={"role_arn": arn}
            )

        assert response.status_code == 200
        assert response.json()["role_arn"] == arn

    async def test_role_in_another_aws_account_is_refused_without_calling_aws(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        mock = AsyncMock()

        with patch(VERIFY_PATH, mock):
            response = await authenticated_async_client.post(
                verify_url(body["account"]["id"]),
                json={"role_arn": "arn:aws:iam::999999999999:role/CutCostsReadOnlyRole"},
            )

        assert response.status_code == 400
        mock.assert_not_awaited()
        assert (await actions(db_session))[-1] == "cloud_account.verification_failed"

    async def test_failure_marks_the_account_in_error_and_is_audited(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        account_id = body["account"]["id"]

        refused = AWSRoleError("AssumeRole refused (AccessDenied)")
        with patch(VERIFY_PATH, AsyncMock(side_effect=refused)):
            response = await authenticated_async_client.post(verify_url(account_id))

        assert response.status_code == 400
        assert "AccessDenied" in response.json()["detail"]
        account = (await db_session.execute(select(CloudAccount))).scalar_one()
        await db_session.refresh(account)
        assert account.connection_status == "error"
        assert account.scheduled_scan_enabled is False
        assert await actions(db_session) == [
            "cloud_account.role_issued",
            "cloud_account.verification_failed",
        ]

    async def test_another_tenant_cannot_verify(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        headers = await other_user_headers(db_session)
        mock = AsyncMock()

        with patch(VERIFY_PATH, mock):
            response = await authenticated_async_client.post(
                verify_url(body["account"]["id"]), headers=headers
            )

        assert response.status_code == 404
        mock.assert_not_awaited()

    async def test_another_tenant_starting_the_same_aws_account_gets_its_own_external_id(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        mine = await start(authenticated_async_client)
        headers = await other_user_headers(db_session)

        response = await authenticated_async_client.post(
            INIT_URL,
            json={"aws_account_id": AWS_ID, "account_name": "Theirs"},
            headers=headers,
        )

        assert response.status_code == 201
        theirs = response.json()
        assert theirs["account"]["id"] != mine["account"]["id"]
        assert theirs["external_id"] != mine["external_id"]


class TestNoSecretForRoleAccounts:
    async def test_patch_with_keys_on_a_role_account_is_refused(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        body = await start(authenticated_async_client)
        account_id = body["account"]["id"]

        response = await authenticated_async_client.patch(
            f"/api/v1/accounts/{account_id}",
            json={
                "aws_access_key_id": "AKIAIOSFODNN7EXAMPLE",
                "aws_secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            },
        )

        assert response.status_code == 400
        assert await raw_secret_column(db_session, account_id) is None

    async def test_database_refuses_a_secret_on_a_role_account(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        await start(authenticated_async_client)
        account = (await db_session.execute(select(CloudAccount))).scalar_one()

        account.credentials_encrypted = b"not allowed"
        with pytest.raises(IntegrityError):
            await db_session.commit()
        await db_session.rollback()


class TestUniqueness:
    async def test_same_account_twice_in_one_organization_is_refused_by_the_database(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession
    ) -> None:
        await start(authenticated_async_client)
        existing = (await db_session.execute(select(CloudAccount))).scalar_one()

        db_session.add(
            CloudAccount(
                user_id=existing.user_id,
                organization_id=existing.organization_id,
                provider="aws",
                account_name="Duplicate",
                account_identifier=AWS_ID,
                connection_method="role",
            )
        )
        with pytest.raises(IntegrityError):
            await db_session.commit()
        await db_session.rollback()


class TestRoleUpdate:
    """A role deployed from an older template: AWS-20 is refused until it is updated."""

    TEMPLATE = "https://templates.example/cutcosts-readonly-role-v2.yaml"

    async def test_shows_the_stack_and_the_current_template(
        self, authenticated_async_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "AWS_ROLE_TEMPLATE_URL", self.TEMPLATE)
        monkeypatch.setattr(settings, "AWS_ROLE_LAUNCH_REGION", "eu-north-1")
        account_id = (await start(authenticated_async_client))["account"]["id"]

        response = await authenticated_async_client.get(update_url(account_id))

        assert response.status_code == 200, response.text
        body = response.json()
        assert body["template_url"] == self.TEMPLATE
        assert body["stack_name"] == settings.AWS_ROLE_STACK_NAME
        assert body["console_url"].startswith("https://eu-north-1.console.aws.amazon.com/")
        assert body["console_url"].endswith(f"filteringText={settings.AWS_ROLE_STACK_NAME}")

    async def test_another_tenant_gets_nothing(
        self,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "AWS_ROLE_TEMPLATE_URL", self.TEMPLATE)
        account_id = (await start(authenticated_async_client))["account"]["id"]
        headers = await other_user_headers(db_session)
        response = await authenticated_async_client.get(update_url(account_id), headers=headers)
        assert response.status_code == 404
