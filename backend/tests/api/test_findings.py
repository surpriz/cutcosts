"""Findings API (V0-09, V0-10): isolation, free / paid, statuses, corrections, audit."""

from datetime import timedelta
from decimal import Decimal

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import persist_drafts
from app.core.security import create_access_token
from app.domain.enums import FindingStatus, MemberRole
from app.domain.findings_service import utcnow
from app.models.finding import Finding, Resource
from app.models.organization import AuditLog, Member
from app.models.user import User
from app.schemas.finding import MASKED_IDENTIFIER
from app.workers.tasks import wake_expired_snoozes_and_audit
from tests.factories import (
    FX,
    IDLE_VOLUME,
    PUBLIC_BUCKET,
    Tenant,
    add_controls,
    make_tenant,
    tenant_for,
    volume_draft,
)


async def _seed(db: AsyncSession, tenant: Tenant) -> tuple[Finding, Finding]:
    """One idle volume (saving 25 USD) and one public bucket (pure risk)."""
    await add_controls(db, IDLE_VOLUME, PUBLIC_BUCKET)
    [volume] = await persist_drafts(
        db, tenant.context(), IDLE_VOLUME, [volume_draft("vol-0abc", tags={"Owner": "ops"})], FX
    )
    bucket_draft = volume_draft("arn:aws:s3:::acme-public", saving="0")
    [bucket] = await persist_drafts(db, tenant.context(), PUBLIC_BUCKET, [bucket_draft], FX)
    await db.commit()
    return volume, bucket


async def _audit(db: AsyncSession, action: str) -> list[AuditLog]:
    result = await db.execute(select(AuditLog).where(AuditLog.action == action))
    return list(result.scalars().all())


def _auth(user: User) -> dict[str, str]:
    token = create_access_token(data={"sub": str(user.id)}, expires_delta=timedelta(minutes=5))
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def mine(db_session: AsyncSession, test_user: User) -> Tenant:
    return await tenant_for(db_session, test_user)


@pytest.fixture
async def theirs(db_session: AsyncSession) -> Tenant:
    return await make_tenant(db_session, "victim@example.com", account_name="victim-prod")


class TestList:
    async def test_paid_sees_everything_ranked_by_priority(
        self,
        paid_authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        mine: Tenant,
    ) -> None:
        volume, bucket = await _seed(db_session, mine)

        response = await paid_authenticated_async_client.get("/api/v1/findings")

        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 2
        assert body["redacted"] is False
        assert [item["id"] for item in body["items"]] == [str(bucket.id), str(volume.id)]
        first = body["items"][1]
        assert first["resource_identifier"] == "vol-0abc"
        assert first["owner"] == "ops"
        assert first["fix_guidance"]["cli"].startswith("aws ec2 delete-volume")
        assert first["title_fr"] == "Volume EBS non attaché"
        [entry] = await _audit(db_session, "finding.listed")
        assert entry.organization_id == mine.organization.id

    async def test_free_gets_redacted_rows(
        self,
        authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        mine: Tenant,
    ) -> None:
        await _seed(db_session, mine)

        listed = await authenticated_async_client.get("/api/v1/findings")
        item = listed.json()["items"][1]
        detail = await authenticated_async_client.get(f"/api/v1/findings/{item['id']}")

        assert listed.json()["redacted"] is True
        for payload in (item, detail.json()):
            assert payload["redacted"] is True
            assert payload["resource_identifier"] == MASKED_IDENTIFIER
            for withheld in (
                "resource_pk",
                "resource_name",
                "region",
                "owner",
                "monthly_cost",
                "evidence",
                "fix_guidance",
                "ignore_reason",
            ):
                assert withheld not in payload
            assert Decimal(payload["monthly_saving"]) == Decimal("25")
        assert "vol-0abc" not in listed.text + detail.text

    async def test_filters_by_status(
        self,
        paid_authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        mine: Tenant,
    ) -> None:
        volume, _ = await _seed(db_session, mine)
        volume.status = FindingStatus.IGNORED.value
        volume.ignore_reason = "kept on purpose"
        await db_session.commit()

        response = await paid_authenticated_async_client.get(
            "/api/v1/findings", params={"status": ["open", "acknowledged"]}
        )

        assert [item["control_id"] for item in response.json()["items"]] == ["AWS-01"]


class TestIsolation:
    async def test_other_tenant_findings_are_invisible_and_untouchable(
        self,
        paid_authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        mine: Tenant,
        theirs: Tenant,
    ) -> None:
        await _seed(db_session, mine)
        foreign, _ = await _seed(db_session, theirs)
        client = paid_authenticated_async_client

        listed = await client.get("/api/v1/findings")
        filtered = await client.get(
            "/api/v1/findings", params={"cloud_account_id": str(theirs.account.id)}
        )
        detail = await client.get(f"/api/v1/findings/{foreign.id}")
        status_change = await client.patch(
            f"/api/v1/findings/{foreign.id}/status", json={"status": "acknowledged"}
        )
        correction = await client.patch(
            f"/api/v1/assets/{foreign.resource_id}", json={"environment": "dev"}
        )

        assert str(foreign.id) not in listed.text
        assert filtered.json()["total"] == 0
        assert detail.status_code == 404
        assert status_change.status_code == 404
        assert correction.status_code == 404

        await db_session.refresh(foreign)
        resource = await db_session.get(Resource, foreign.resource_id)
        assert resource is not None
        await db_session.refresh(resource)
        assert foreign.status == FindingStatus.OPEN.value
        assert resource.environment_locked is False
        foreign_audit = await db_session.execute(
            select(AuditLog).where(AuditLog.organization_id == theirs.organization.id)
        )
        assert foreign_audit.scalars().all() == []

    async def test_the_other_tenant_sees_only_its_own(
        self,
        async_client: AsyncClient,
        db_session: AsyncSession,
        mine: Tenant,
        theirs: Tenant,
    ) -> None:
        own, _ = await _seed(db_session, mine)
        await _seed(db_session, theirs)

        response = await async_client.get("/api/v1/findings", headers=_auth(theirs.user))

        assert response.json()["total"] == 2
        assert str(own.id) not in response.text


class TestStatus:
    async def _patch(self, client: AsyncClient, finding_id: object, **payload: object):  # type: ignore[no-untyped-def]
        # Pass the id, not the row: a refused change rolls the shared test
        # session back and expires every loaded row.
        return await client.patch(f"/api/v1/findings/{finding_id}/status", json=payload)

    async def test_acknowledge_is_applied_and_audited(
        self,
        paid_authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        mine: Tenant,
        test_user: User,
    ) -> None:
        volume, _ = await _seed(db_session, mine)
        volume_id = volume.id

        response = await self._patch(
            paid_authenticated_async_client, volume_id, status="acknowledged"
        )

        assert response.status_code == 200
        assert response.json()["status"] == "acknowledged"
        [entry] = await _audit(db_session, "finding.status_changed")
        assert entry.actor == str(test_user.id)
        assert entry.target == str(volume_id)
        assert entry.details == {
            "from": "open",
            "to": "acknowledged",
            "reason": None,
            "snoozed_until": None,
        }

    async def test_ignore_needs_a_reason(
        self, paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
    ) -> None:
        volume, _ = await _seed(db_session, mine)
        volume_id = volume.id
        client = paid_authenticated_async_client

        refused = await self._patch(client, volume_id, status="ignored", reason="  ")
        accepted = await self._patch(client, volume_id, status="ignored", reason="Kept for audits")

        assert refused.status_code == 422
        assert accepted.status_code == 200
        assert accepted.json()["ignore_reason"] == "Kept for audits"

    async def test_snooze_needs_a_future_date(
        self, paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
    ) -> None:
        volume, _ = await _seed(db_session, mine)
        volume_id = volume.id
        client = paid_authenticated_async_client
        past = (utcnow() - timedelta(days=1)).isoformat()
        future = (utcnow() + timedelta(days=7)).isoformat() + "Z"

        assert (await self._patch(client, volume_id, status="snoozed")).status_code == 422
        assert (
            await self._patch(client, volume_id, status="snoozed", snoozed_until=past)
        ).status_code == 422
        accepted = await self._patch(client, volume_id, status="snoozed", snoozed_until=future)
        assert accepted.status_code == 200
        assert accepted.json()["status"] == "snoozed"

    async def test_resolved_is_never_manual(
        self, paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
    ) -> None:
        volume, _ = await _seed(db_session, mine)
        volume_id = volume.id

        response = await self._patch(paid_authenticated_async_client, volume_id, status="resolved")

        assert response.status_code == 422
        await db_session.refresh(volume)
        assert volume.status == FindingStatus.OPEN.value
        assert await _audit(db_session, "finding.status_changed") == []

    async def test_free_plan_cannot_change_a_status(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
    ) -> None:
        volume, _ = await _seed(db_session, mine)
        volume_id = volume.id

        response = await self._patch(authenticated_async_client, volume_id, status="acknowledged")

        assert response.status_code == 403

    async def test_viewer_cannot_change_a_status(
        self, paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
    ) -> None:
        volume, _ = await _seed(db_session, mine)
        volume_id = volume.id
        member = (
            await db_session.execute(select(Member).where(Member.user_id == mine.user.id))
        ).scalar_one()
        member.role = MemberRole.VIEWER.value
        await db_session.commit()

        response = await self._patch(
            paid_authenticated_async_client, volume_id, status="acknowledged"
        )

        assert response.status_code == 403


class TestSnoozeExpiry:
    async def test_expired_snooze_is_reopened_when_listing(
        self, paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
    ) -> None:
        volume, _ = await _seed(db_session, mine)
        volume.status = FindingStatus.SNOOZED.value
        volume.snoozed_until = utcnow() - timedelta(minutes=1)
        await db_session.commit()

        response = await paid_authenticated_async_client.get("/api/v1/findings")

        item = next(i for i in response.json()["items"] if i["id"] == str(volume.id))
        assert item["status"] == "open"
        assert item["snoozed_until"] is None
        [entry] = await _audit(db_session, "finding.snooze_expired")
        assert entry.actor == "system:scheduler"

    async def test_scheduler_wakes_every_tenant_but_not_future_snoozes(
        self, db_session: AsyncSession, mine: Tenant, theirs: Tenant
    ) -> None:
        mine_volume, mine_bucket = await _seed(db_session, mine)
        their_volume, _ = await _seed(db_session, theirs)
        now = utcnow()
        for finding, until in (
            (mine_volume, now - timedelta(hours=1)),
            (their_volume, now - timedelta(hours=1)),
            (mine_bucket, now + timedelta(days=1)),
        ):
            finding.status = FindingStatus.SNOOZED.value
            finding.snoozed_until = until
        await db_session.commit()

        result = await wake_expired_snoozes_and_audit(db_session)

        assert result == {"woken": 2}
        for finding in (mine_volume, their_volume, mine_bucket):
            await db_session.refresh(finding)
        assert mine_volume.status == their_volume.status == FindingStatus.OPEN.value
        assert mine_bucket.status == FindingStatus.SNOOZED.value
        audited = {e.organization_id for e in await _audit(db_session, "finding.snooze_expired")}
        assert audited == {mine.organization.id, theirs.organization.id}


class TestResourceCorrection:
    async def test_correction_reaches_findings_and_survives_scans(
        self,
        paid_authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        mine: Tenant,
        test_user: User,
    ) -> None:
        volume, _ = await _seed(db_session, mine)
        # "acme-prod" account: deduced as prod.
        assert volume.environment == "prod"
        priority_before = volume.priority_score

        response = await paid_authenticated_async_client.patch(
            f"/api/v1/assets/{volume.resource_id}",
            json={"environment": "dev", "owner": "  data   team "},
        )

        assert response.status_code == 200
        assert response.json() == {
            "id": str(volume.resource_id),
            "resource_type": "ebs_volume",
            "environment": "dev",
            "environment_locked": True,
            "owner": "data team",
            "owner_locked": True,
            "findings_updated": 1,
        }
        await db_session.refresh(volume)
        assert volume.environment == "dev"
        assert volume.owner == "data team"
        # Low severity: 10 EUR x (0.3 - 1.0) less risk weight, saving unchanged.
        assert volume.priority_score == priority_before - Decimal("7")

        [entry] = await _audit(db_session, "resource.corrected")
        assert entry.actor == str(test_user.id)
        assert entry.details == {
            "changes": {
                "environment": {"from": "prod", "to": "dev"},
                "owner": {"from": "ops", "to": "data team"},
            },
            "findings_updated": 1,
        }

        # Next scan: tags say production and another owner. The user wins.
        rescan = volume_draft("vol-0abc", tags={"env": "production", "Owner": "someone-else"})
        [after] = await persist_drafts(db_session, mine.context(), IDLE_VOLUME, [rescan], FX)
        assert after.environment == "dev"
        assert after.owner == "data team"

    async def test_owner_alone_keeps_the_deduced_environment_unlocked(
        self, paid_authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
    ) -> None:
        volume, _ = await _seed(db_session, mine)

        response = await paid_authenticated_async_client.patch(
            f"/api/v1/assets/{volume.resource_id}", json={"owner": "finops"}
        )

        assert response.json()["environment_locked"] is False
        assert response.json()["owner_locked"] is True

    @pytest.mark.parametrize(
        "payload",
        [{}, {"environment": "qa"}, {"owner": "   "}, {"owner": "x" * 256}, {"extra": 1}],
    )
    async def test_invalid_corrections_are_refused(
        self,
        paid_authenticated_async_client: AsyncClient,
        db_session: AsyncSession,
        mine: Tenant,
        payload: dict[str, object],
    ) -> None:
        volume, _ = await _seed(db_session, mine)

        response = await paid_authenticated_async_client.patch(
            f"/api/v1/assets/{volume.resource_id}", json=payload
        )

        assert response.status_code == 422
        assert await _audit(db_session, "resource.corrected") == []

    async def test_free_plan_cannot_correct(
        self, authenticated_async_client: AsyncClient, db_session: AsyncSession, mine: Tenant
    ) -> None:
        volume, _ = await _seed(db_session, mine)

        response = await authenticated_async_client.patch(
            f"/api/v1/assets/{volume.resource_id}", json={"environment": "dev"}
        )

        assert response.status_code == 403
        resource = await db_session.get(Resource, volume.resource_id)
        assert resource is not None
        await db_session.refresh(resource)
        assert resource.environment_locked is False
