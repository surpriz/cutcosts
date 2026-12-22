"""API-level checks of the foundations: provider freeze, audit, no secret in logs."""

import logging
import re
from pathlib import Path

from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.cloud_account import CloudAccount
from app.models.organization import AuditLog
from app.models.user import User
from app.services.organizations import get_organization_for_user

APP_DIR = Path(__file__).resolve().parents[2] / "app"

AWS_ACCOUNT = {
    "provider": "aws",
    "account_name": "Test AWS Account",
    "account_identifier": "123456789012",
    "aws_access_key_id": "AKIAIOSFODNN7EXAMPLE",
    "aws_secret_access_key": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
    "regions": ["eu-west-1"],
}

FROZEN_ACCOUNTS = [
    {
        "provider": "azure",
        "account_name": "Azure",
        "account_identifier": "abcdef12-3456-7890-abcd-ef1234567890",
        "azure_tenant_id": "12345678-1234-1234-1234-123456789abc",
        "azure_client_id": "87654321-4321-4321-4321-abc987654321",
        "azure_client_secret": "secret",
        "azure_subscription_id": "abcdef12-3456-7890-abcd-ef1234567890",
    },
    {
        "provider": "gcp",
        "account_name": "GCP",
        "account_identifier": "my-project",
        "gcp_project_id": "my-project",
        "gcp_service_account_json": "{}",
    },
    {
        "provider": "microsoft365",
        "account_name": "M365",
        "account_identifier": "12345678-1234-1234-1234-123456789abc",
        "microsoft365_tenant_id": "12345678-1234-1234-1234-123456789abc",
        "microsoft365_client_id": "87654321-4321-4321-4321-abc987654321",
        "microsoft365_client_secret": "secret",
    },
]


class TestProviderFreeze:
    def test_only_aws_accepts_new_connections_by_default(self) -> None:
        assert settings.enabled_providers == frozenset({"aws"})

    async def test_frozen_providers_are_refused_and_nothing_is_stored(
        self,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
    ) -> None:
        for payload in FROZEN_ACCOUNTS:
            response = await authenticated_async_client.post("/api/v1/accounts/", json=payload)

            assert response.status_code == 403, payload["provider"]
            assert "not available" in response.json()["detail"]

        accounts = (await db_session.execute(select(CloudAccount))).scalars().all()
        assert accounts == []

    async def test_aws_keys_are_refused_and_nothing_is_stored(
        self,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
    ) -> None:
        response = await authenticated_async_client.post("/api/v1/accounts/", json=AWS_ACCOUNT)

        assert response.status_code == 400
        assert "role" in response.json()["detail"]
        assert (await db_session.execute(select(CloudAccount))).scalars().all() == []

    async def test_aws_role_account_is_attached_to_the_organization_and_audited(
        self,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        test_user: User,
    ) -> None:
        response = await authenticated_async_client.post(
            "/api/v1/accounts/aws/role",
            json={"aws_account_id": "123456789012", "account_name": "Prod"},
        )

        assert response.status_code == 201
        organization = await get_organization_for_user(db_session, test_user.id)
        assert organization is not None
        account = (await db_session.execute(select(CloudAccount))).scalar_one()
        assert account.organization_id == organization.id
        assert account.client_id is not None
        assert account.connection_method == "role"

        entry = (await db_session.execute(select(AuditLog))).scalar_one()
        assert entry.organization_id == organization.id
        assert entry.action == "cloud_account.role_issued"
        assert entry.target == str(account.id)
        assert entry.actor == str(test_user.id)
        assert account.external_id not in str(entry.details)

    async def test_deleting_an_account_is_audited(
        self,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
    ) -> None:
        created = await authenticated_async_client.post(
            "/api/v1/accounts/aws/role",
            json={"aws_account_id": "123456789012", "account_name": "Prod"},
        )
        account_id = created.json()["account"]["id"]

        response = await authenticated_async_client.delete(f"/api/v1/accounts/{account_id}")

        assert response.status_code == 204
        actions = [
            row.action
            for row in (await db_session.execute(select(AuditLog).order_by(AuditLog.at))).scalars()
        ]
        assert sorted(actions) == ["cloud_account.deleted", "cloud_account.role_issued"]


class TestNoSecretInLogs:
    async def test_stripe_webhook_logs_no_part_of_the_secret(
        self, async_client: AsyncClient, caplog, monkeypatch
    ) -> None:
        webhook_secret = "whsec_test_0123456789abcdefghijklmnopqrstuvwxyz"
        signature = "t=1700000000,v1=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
        monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", webhook_secret)

        with caplog.at_level(logging.DEBUG):
            response = await async_client.post(
                "/api/v1/subscriptions/webhooks/stripe",
                content=b"{}",
                headers={"stripe-signature": signature},
            )

        assert response.status_code == 400
        assert webhook_secret[:8] not in caplog.text
        assert signature[:20] not in caplog.text

    def test_no_log_call_slices_a_secret(self) -> None:
        """Guard: logging a prefix of a key, secret, token or password is forbidden."""
        sliced_secret = re.compile(
            r"(secret|access_key|api_key|token|password|signature)\w*(\.\w+)*\[[^\]]*:[^\]]*\]",
            re.IGNORECASE,
        )
        offenders = []
        for path in APP_DIR.rglob("*.py"):
            lines = path.read_text(encoding="utf-8").splitlines()
            for number, line in enumerate(lines, start=1):
                context = " ".join(lines[max(0, number - 4) : number])
                is_logging = re.search(r"\blogg(er|ing)\.|\bprint\(", context)
                if is_logging and sliced_secret.search(line):
                    offenders.append(f"{path.relative_to(APP_DIR)}:{number}: {line.strip()}")

        assert offenders == []
