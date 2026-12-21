"""Tenant isolation: one organization never sees another's data."""

import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import persist_drafts
from app.core.tenancy import TenantScopeError, get_owned, get_owned_or_404, scoped
from app.crud import user as user_crud
from app.models.cloud_account import CloudAccount
from app.models.finding import Finding
from app.models.organization import AuditLog, ManagedClient, Member, Organization
from app.models.scan import Scan
from app.models.user import User
from app.schemas.user import UserCreate
from app.services import audit
from app.services.organizations import (
    ensure_personal_organization,
    get_organization_for_user,
)
from tests.factories import FX, IDLE_VOLUME, add_controls, make_tenant, volume_draft


class TestScopedQueries:
    async def test_list_only_returns_own_rows(self, db_session: AsyncSession) -> None:
        one = await make_tenant(db_session, "a@example.com")
        two = await make_tenant(db_session, "b@example.com")
        await add_controls(db_session, IDLE_VOLUME)
        await persist_drafts(db_session, one.context(), IDLE_VOLUME, [volume_draft("vol-1")], FX)
        await persist_drafts(db_session, two.context(), IDLE_VOLUME, [volume_draft("vol-2")], FX)

        for tenant in (one, two):
            accounts = (
                (
                    await db_session.execute(
                        scoped(select(CloudAccount), CloudAccount, tenant.organization.id)
                    )
                )
                .scalars()
                .all()
            )
            findings = (
                (await db_session.execute(scoped(select(Finding), Finding, tenant.organization.id)))
                .scalars()
                .all()
            )

            assert [a.id for a in accounts] == [tenant.account.id]
            assert len(findings) == 1
            assert findings[0].organization_id == tenant.organization.id

    async def test_fetch_by_id_refuses_a_foreign_row(self, db_session: AsyncSession) -> None:
        one = await make_tenant(db_session, "a@example.com")
        two = await make_tenant(db_session, "b@example.com")

        assert await get_owned(db_session, CloudAccount, one.account.id, one.organization.id)
        assert (
            await get_owned(db_session, CloudAccount, two.account.id, one.organization.id) is None
        )

    async def test_foreign_and_missing_rows_get_the_same_404(
        self, db_session: AsyncSession
    ) -> None:
        one = await make_tenant(db_session, "a@example.com")
        two = await make_tenant(db_session, "b@example.com")

        for object_id in (two.account.id, uuid.uuid4()):
            with pytest.raises(HTTPException) as error:
                await get_owned_or_404(db_session, CloudAccount, object_id, one.organization.id)
            assert error.value.status_code == 404
            assert error.value.detail == "Not found"

    async def test_account_cannot_be_stored_without_organization(
        self, db_session: AsyncSession
    ) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        db_session.add(
            CloudAccount(
                user_id=tenant.user.id,
                organization_id=None,
                provider="aws",
                account_name="legacy",
                account_identifier="000000000000",
            )
        )

        with pytest.raises(IntegrityError):
            await db_session.flush()
        await db_session.rollback()

    async def test_account_children_are_scoped_through_their_account(
        self, db_session: AsyncSession
    ) -> None:
        one = await make_tenant(db_session, "a@example.com")
        two = await make_tenant(db_session, "b@example.com")
        scan = Scan(cloud_account_id=one.account.id, scan_type="manual", status="completed")
        db_session.add(scan)
        await db_session.flush()

        assert await get_owned(db_session, Scan, scan.id, one.organization.id) is scan
        assert await get_owned(db_session, Scan, scan.id, two.organization.id) is None

    @pytest.mark.parametrize("bad", [None, "", "not-a-uuid"])
    def test_organization_is_never_optional(self, bad: object) -> None:
        with pytest.raises(TenantScopeError):
            scoped(select(CloudAccount), CloudAccount, bad)  # type: ignore[arg-type]

    def test_model_without_tenant_column_is_refused(self) -> None:
        with pytest.raises(TenantScopeError):
            scoped(select(User), User, uuid.uuid4())


class TestOrganizationLifecycle:
    async def test_signup_creates_organization_owner_and_default_client(
        self, db_session: AsyncSession
    ) -> None:
        user = await user_crud.create_user(
            db_session,
            UserCreate(email="new@example.com", password="Str0ng!Passw0rd", full_name="New"),
        )

        organization = await get_organization_for_user(db_session, user.id)
        assert organization is not None
        assert (organization.type, organization.display_currency) == ("direct", "EUR")
        member = (
            await db_session.execute(select(Member).where(Member.user_id == user.id))
        ).scalar_one()
        assert member.role == "owner"
        client = (
            await db_session.execute(
                select(ManagedClient).where(ManagedClient.organization_id == organization.id)
            )
        ).scalar_one()
        assert client.is_default is True

    async def test_oauth_signup_creates_organization(self, db_session: AsyncSession) -> None:
        user = await user_crud.create_oauth_user(db_session, "oauth@example.com", "O", "google")
        assert await get_organization_for_user(db_session, user.id) is not None

    async def test_ensure_is_idempotent(self, db_session: AsyncSession, test_user: User) -> None:
        first = await ensure_personal_organization(db_session, test_user)
        second = await ensure_personal_organization(db_session, test_user)

        assert first.id == second.id
        organizations = (await db_session.execute(select(Organization))).scalars().all()
        assert len(organizations) == 1

    async def test_two_users_get_two_organizations(self, db_session: AsyncSession) -> None:
        one = await make_tenant(db_session, "a@example.com")
        two = await make_tenant(db_session, "b@example.com")
        assert one.organization.id != two.organization.id

    async def test_deleting_the_last_member_deletes_the_organization(
        self, db_session: AsyncSession
    ) -> None:
        user = await user_crud.create_user(
            db_session,
            UserCreate(email="bye@example.com", password="Str0ng!Passw0rd", full_name="Bye"),
        )
        other = await make_tenant(db_session, "stay@example.com")

        await user_crud.delete_user(db_session, user)

        remaining = (await db_session.execute(select(Organization))).scalars().all()
        assert [o.id for o in remaining] == [other.organization.id]


class TestAudit:
    async def test_record_is_scoped_and_drops_secrets(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")

        entry = await audit.record(
            db_session,
            organization_id=tenant.organization.id,
            actor=str(tenant.user.id),
            action=audit.ACCOUNT_CONNECTED,
            target=str(tenant.account.id),
            details={
                "provider": "aws",
                "aws_secret_access_key": "should-never-be-stored",
                "access_key_id": "AKIAEXAMPLE",
                "api_token": "t",
            },
        )

        assert entry.details == {"provider": "aws"}
        stored = (await db_session.execute(select(AuditLog))).scalar_one()
        assert stored.organization_id == tenant.organization.id
