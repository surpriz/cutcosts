"""Checks engine and finding lifecycle: dedup, auto-resolution, statuses, ledger."""

from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import (
    Check,
    CheckContext,
    CheckRegistry,
    FindingDraft,
    account_resource,
    persist_drafts,
    sync_controls,
)
from app.checks.engine.registry import DuplicateControlError
from app.domain.enums import FindingStatus
from app.domain.findings_service import (
    FindingRuleError,
    change_status,
    resolve_missing,
)
from app.domain.money import Money
from app.models.finding import Control, Finding, Resource, SavingsLedger
from tests.factories import (
    FX,
    IDLE_VOLUME,
    PUBLIC_BUCKET,
    add_controls,
    guidance,
    make_tenant,
    volume_draft,
)

T0 = datetime(2027, 1, 10, 8, 0, 0)
T1 = T0 + timedelta(days=1)


async def _count(db: AsyncSession, model: type) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


class TestDeduplication:
    async def test_same_problem_twice_is_one_finding(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await add_controls(db_session, IDLE_VOLUME)

        [first] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft(saving="25")], FX, now=T0
        )
        [second] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft(saving="30")], FX, now=T1
        )

        assert first.id == second.id
        assert await _count(db_session, Finding) == 1
        assert await _count(db_session, Resource) == 1
        assert second.first_seen_at == T0
        assert second.last_seen_at == T1
        assert second.monthly_saving == Decimal("30")

    async def test_same_resource_id_in_two_accounts_is_two_findings(
        self, db_session: AsyncSession
    ) -> None:
        one = await make_tenant(db_session, "a@example.com")
        two = await make_tenant(db_session, "b@example.com")
        await add_controls(db_session, IDLE_VOLUME)

        [f1] = await persist_drafts(db_session, one.context(), IDLE_VOLUME, [volume_draft()], FX)
        [f2] = await persist_drafts(db_session, two.context(), IDLE_VOLUME, [volume_draft()], FX)

        assert f1.id != f2.id
        assert f1.dedup_key != f2.dedup_key
        assert f1.organization_id == one.organization.id
        assert f2.organization_id == two.organization.id


class TestNormalization:
    async def test_priority_is_in_euros_after_conversion(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com", account_name="acme-prod")
        await add_controls(db_session, IDLE_VOLUME)

        [finding] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft(saving="125")], FX
        )

        # 125 USD = 100 EUR, plus low severity in prod (10 EUR equivalent).
        assert finding.currency == "USD"
        assert finding.monthly_saving == Decimal("125")
        assert finding.priority_score == Decimal("110")

    async def test_environment_and_owner_come_from_tags(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com", account_name="acme-prod")
        await add_controls(db_session, IDLE_VOLUME)
        draft = volume_draft(tags={"Environment": "dev", "Owner": "platform"})

        [finding] = await persist_drafts(db_session, tenant.context(), IDLE_VOLUME, [draft], FX)

        assert finding.environment == "dev"
        assert finding.owner == "platform"

    async def test_user_correction_survives_the_next_scan(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com", account_name="acme-prod")
        await add_controls(db_session, IDLE_VOLUME)
        [finding] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft()], FX
        )
        resource = await db_session.get(Resource, finding.resource_id)
        assert resource is not None and resource.environment == "prod"

        resource.environment = "dev"
        resource.environment_locked = True
        await db_session.flush()
        [again] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft()], FX
        )

        assert again.environment == "dev"

    async def test_account_level_control_uses_the_synthetic_account_resource(
        self, db_session: AsyncSession
    ) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await add_controls(db_session, PUBLIC_BUCKET)
        context = tenant.context()
        draft = FindingDraft(
            resource=account_resource(context),
            monthly_cost=Money.zero("USD"),
            monthly_saving=Money.zero("USD"),
            evidence={"root_mfa": False},
            fix_guidance=guidance("root", reversible=True),
        )

        [finding] = await persist_drafts(db_session, context, PUBLIC_BUCKET, [draft], FX)

        resource = await db_session.get(Resource, finding.resource_id)
        assert resource is not None
        assert resource.resource_type == "account"
        assert resource.resource_id == tenant.account.account_identifier
        assert finding.monthly_saving == Decimal("0")
        # A pure risk records no saving.
        assert await _count(db_session, SavingsLedger) == 0

    async def test_finding_without_evidence_is_refused(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await add_controls(db_session, IDLE_VOLUME)
        draft = volume_draft()
        empty = FindingDraft(
            resource=draft.resource,
            monthly_cost=draft.monthly_cost,
            monthly_saving=draft.monthly_saving,
            evidence={},
            fix_guidance=draft.fix_guidance,
        )

        with pytest.raises(FindingRuleError):
            await persist_drafts(db_session, tenant.context(), IDLE_VOLUME, [empty], FX)


class TestAutomaticResolution:
    async def test_missing_finding_is_resolved_and_saving_realized(
        self, db_session: AsyncSession
    ) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await add_controls(db_session, IDLE_VOLUME)
        kept, gone = await persist_drafts(
            db_session,
            tenant.context(),
            IDLE_VOLUME,
            [volume_draft("vol-keep"), volume_draft("vol-gone", saving="40")],
            FX,
            now=T0,
        )

        resolved = await resolve_missing(
            db_session,
            organization_id=tenant.organization.id,
            cloud_account_id=tenant.account.id,
            seen_dedup_keys=[kept.dedup_key],
            control_ids=[IDLE_VOLUME.id],
            scan_complete=True,
            now=T1,
        )

        assert [f.id for f in resolved] == [gone.id]
        assert gone.status == FindingStatus.RESOLVED.value
        assert gone.resolved_at == T1
        assert kept.status == FindingStatus.OPEN.value
        ledger = (
            await db_session.execute(
                select(SavingsLedger).where(SavingsLedger.finding_id == gone.id)
            )
        ).scalar_one()
        assert ledger.realized_at == T1
        assert ledger.amount == Decimal("40")

    async def test_partial_scan_resolves_nothing(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await add_controls(db_session, IDLE_VOLUME)
        [finding] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft()], FX
        )

        resolved = await resolve_missing(
            db_session,
            organization_id=tenant.organization.id,
            cloud_account_id=tenant.account.id,
            seen_dedup_keys=[],
            control_ids=[IDLE_VOLUME.id],
            scan_complete=False,
        )

        assert resolved == []
        assert finding.status == FindingStatus.OPEN.value

    async def test_only_controls_that_ran_are_resolved(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await add_controls(db_session, IDLE_VOLUME, PUBLIC_BUCKET)
        [finding] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft()], FX
        )

        resolved = await resolve_missing(
            db_session,
            organization_id=tenant.organization.id,
            cloud_account_id=tenant.account.id,
            seen_dedup_keys=[],
            control_ids=[PUBLIC_BUCKET.id],
            scan_complete=True,
        )

        assert resolved == []
        assert finding.status == FindingStatus.OPEN.value

    async def test_resolution_never_touches_another_organization(
        self, db_session: AsyncSession
    ) -> None:
        one = await make_tenant(db_session, "a@example.com")
        two = await make_tenant(db_session, "b@example.com")
        await add_controls(db_session, IDLE_VOLUME)
        [theirs] = await persist_drafts(
            db_session, two.context(), IDLE_VOLUME, [volume_draft()], FX
        )

        # Organization one passes the account of organization two.
        resolved = await resolve_missing(
            db_session,
            organization_id=one.organization.id,
            cloud_account_id=two.account.id,
            seen_dedup_keys=[],
            control_ids=[IDLE_VOLUME.id],
            scan_complete=True,
        )

        assert resolved == []
        assert theirs.status == FindingStatus.OPEN.value

    async def test_resolved_finding_that_comes_back_is_reopened(
        self, db_session: AsyncSession
    ) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await add_controls(db_session, IDLE_VOLUME)
        [finding] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft()], FX, now=T0
        )
        await resolve_missing(
            db_session,
            organization_id=tenant.organization.id,
            cloud_account_id=tenant.account.id,
            seen_dedup_keys=[],
            control_ids=[IDLE_VOLUME.id],
            scan_complete=True,
            now=T1,
        )

        [back] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft()], FX, now=T1
        )

        assert back.id == finding.id
        assert back.status == FindingStatus.OPEN.value
        assert back.resolved_at is None
        ledger = (await db_session.execute(select(SavingsLedger))).scalar_one()
        assert ledger.realized_at is None


class TestStatusChanges:
    async def _finding(self, db: AsyncSession) -> Finding:
        tenant = await make_tenant(db, "a@example.com")
        await add_controls(db, IDLE_VOLUME)
        [finding] = await persist_drafts(db, tenant.context(), IDLE_VOLUME, [volume_draft()], FX)
        return finding

    async def test_ignoring_requires_a_reason(self, db_session: AsyncSession) -> None:
        finding = await self._finding(db_session)

        for reason in (None, "", "   "):
            with pytest.raises(FindingRuleError):
                await change_status(db_session, finding, FindingStatus.IGNORED, reason=reason)

        await change_status(db_session, finding, FindingStatus.IGNORED, reason="Kept for audit")
        assert finding.status == "ignored"
        assert finding.ignore_reason == "Kept for audit"

    async def test_snoozing_requires_a_future_date(self, db_session: AsyncSession) -> None:
        finding = await self._finding(db_session)

        with pytest.raises(FindingRuleError):
            await change_status(db_session, finding, FindingStatus.SNOOZED, now=T0)
        with pytest.raises(FindingRuleError):
            await change_status(
                db_session, finding, FindingStatus.SNOOZED, snoozed_until=T0, now=T1
            )

        await change_status(db_session, finding, FindingStatus.SNOOZED, snoozed_until=T1, now=T0)
        assert finding.snoozed_until == T1

    async def test_nobody_resolves_by_hand(self, db_session: AsyncSession) -> None:
        finding = await self._finding(db_session)
        with pytest.raises(FindingRuleError):
            await change_status(db_session, finding, FindingStatus.RESOLVED)

    async def test_user_status_survives_the_next_scan(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await add_controls(db_session, IDLE_VOLUME)
        [finding] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft()], FX
        )
        await change_status(db_session, finding, FindingStatus.ACKNOWLEDGED)

        [again] = await persist_drafts(
            db_session, tenant.context(), IDLE_VOLUME, [volume_draft()], FX
        )

        assert again.status == "acknowledged"


class _Volumes(Check):
    spec = IDLE_VOLUME

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        return [volume_draft()]


class TestRegistry:
    def test_duplicate_control_id_is_refused(self) -> None:
        registry = CheckRegistry()
        registry.register(_Volumes())
        with pytest.raises(DuplicateControlError):
            registry.register(_Volumes())

    def test_lookup_by_provider(self) -> None:
        registry = CheckRegistry()
        check = registry.register(_Volumes())
        assert registry.for_provider("aws") == [check]
        assert registry.for_provider("azure") == []
        assert "AWS-14" in registry and len(registry) == 1

    async def test_sync_controls_writes_the_catalogue(self, db_session: AsyncSession) -> None:
        registry = CheckRegistry()
        registry.register(_Volumes())

        await sync_controls(db_session, registry)
        await sync_controls(db_session, registry)  # idempotent

        control = await db_session.get(Control, "AWS-14")
        assert control is not None
        assert control.title_fr == "Volume EBS non attaché"
        assert control.action_type == "delete"
        assert await _count(db_session, Control) == 1
