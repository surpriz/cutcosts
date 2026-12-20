"""AWS-14 to AWS-20: legacy orphan results -> finding drafts -> findings table."""

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.aws.finops import AWS_FINOPS_CONTROLS, CONTROL_SOURCES
from app.checks.aws.legacy_adapter import adapt_aws_orphans
from app.domain.enums import FindingStatus
from app.models.finding import Control, Finding, SavingsLedger
from app.providers.base import OrphanResourceData
from app.services.findings_sync import (
    sync_aws_legacy_findings,
    sync_aws_legacy_findings_safely,
)
from tests.factories import FX, make_tenant

ACCOUNT = "123456789012"
REGION = "eu-west-3"
T0 = datetime(2027, 1, 10, 8, 0, 0)
T1 = T0 + timedelta(days=1)


def orphan(
    resource_type: str,
    resource_id: str,
    cost: float = 10.0,
    region: str = REGION,
    **metadata: Any,
) -> OrphanResourceData:
    return OrphanResourceData(
        resource_type=resource_type,
        resource_id=resource_id,
        resource_name=None,
        region=region,
        estimated_monthly_cost=cost,
        resource_metadata=metadata,
    )


def unattached_volume(volume_id: str = "vol-0abc", **kw: Any) -> OrphanResourceData:
    return orphan(
        "ebs_volume_unattached", volume_id, 8.0, orphan_type="unattached", age_days=40, **kw
    )


def adapt(*items: OrphanResourceData) -> dict[str, list[Any]]:
    return adapt_aws_orphans(items, ACCOUNT)


# --- positive and negative case per control ---------------------------------


class TestAdapterPerControl:
    def test_aws14_unattached_volume(self) -> None:
        [draft] = adapt(unattached_volume())["AWS-14"]
        assert draft.resource.resource_type == "ebs_volume"
        assert draft.monthly_saving.amount == Decimal("8.00")
        assert draft.monthly_saving.currency == "USD"

    def test_aws14_attached_idle_volume_is_not_aws14(self) -> None:
        idle = orphan("ebs_volume_unattached", "vol-1", orphan_type="attached_idle", age_days=90)
        assert adapt(idle) == {}

    def test_aws15_unassociated_and_never_used_eip(self) -> None:
        drafts = adapt(
            orphan("elastic_ip_unassociated", "eipalloc-1", 3.6, orphan_type="unassociated"),
            orphan("elastic_ip_never_used", "eipalloc-2", 3.6, orphan_type="never_used"),
        )["AWS-15"]
        assert {d.resource.resource_id for d in drafts} == {"eipalloc-1", "eipalloc-2"}

    def test_aws15_other_eip_scenarios_are_ignored(self) -> None:
        assert adapt(orphan("elastic_ip_low_traffic", "eipalloc-3", 3.6)) == {}

    def test_aws16_snapshot_of_deleted_volume_older_than_90_days(self) -> None:
        snap = orphan(
            "ebs_snapshot_orphaned", "snap-1", 5, orphan_type="volume_deleted", age_days=120
        )
        [draft] = adapt(snap)["AWS-16"]
        assert draft.resource.resource_type == "ebs_snapshot"

    @pytest.mark.parametrize(
        "item",
        [
            orphan("ebs_snapshot_orphaned", "snap-2", orphan_type="volume_deleted", age_days=60),
            orphan(
                "ebs_snapshot_orphaned", "snap-3", orphan_type="idle_volume_snapshot", age_days=200
            ),
            orphan(
                "ebs_snapshot_from_deleted_instance",
                "snap-4",
                all_instances_deleted=False,
                age_days=200,
            ),
        ],
    )
    def test_aws16_young_snapshot_or_living_source_is_not_aws16(
        self, item: OrphanResourceData
    ) -> None:
        assert adapt(item) == {}

    def test_aws17_load_balancer_without_target(self) -> None:
        arn = f"arn:aws:elasticloadbalancing:{REGION}:{ACCOUNT}:loadbalancer/app/web/1"
        lb = orphan(
            "load_balancer",
            arn,
            16.4,
            type="application",
            orphan_type="no_target_groups",
            healthy_target_count=0,
        )
        [draft] = adapt(lb)["AWS-17"]
        assert "aws elbv2 delete-load-balancer --load-balancer-arn" in draft.fix_guidance.cli

    def test_aws17_unhealthy_targets_or_migration_are_not_aws17(self) -> None:
        assert (
            adapt(
                orphan("load_balancer", "a", type="application", orphan_type="unhealthy_long_term"),
                orphan(
                    "load_balancer", "b", type="classic", orphan_type="clb_migration_opportunity"
                ),
            )
            == {}
        )

    def test_aws17_classic_lb_gets_an_arn_unique_per_account(self) -> None:
        drafts = adapt(
            orphan(
                "load_balancer",
                "web",
                region="eu-west-1",
                type="classic",
                orphan_type="no_listeners",
            ),
            orphan(
                "load_balancer",
                "web",
                region="eu-west-3",
                type="classic",
                orphan_type="no_listeners",
            ),
        )["AWS-17"]
        ids = {d.resource.resource_id for d in drafts}
        assert ids == {
            f"arn:aws:elasticloadbalancing:eu-west-1:{ACCOUNT}:loadbalancer/web",
            f"arn:aws:elasticloadbalancing:eu-west-3:{ACCOUNT}:loadbalancer/web",
        }
        assert all(
            "aws elb delete-load-balancer --load-balancer-name web" in d.fix_guidance.cli
            for d in drafts
        )

    def test_aws18_stopped_instance_folds_its_volumes(self) -> None:
        drafts = adapt(
            orphan("ec2_instance_stopped", "i-1", 0.8, stopped_days=45),
            orphan("ebs_volume_on_stopped_instance", "vol-a", 12.5, attached_instance_id="i-1"),
            orphan("ebs_volume_on_stopped_instance", "vol-b", 7.5, attached_instance_id="i-1"),
        )
        [draft] = drafts["AWS-18"]
        assert draft.monthly_saving.amount == Decimal("20.00")
        assert draft.evidence["attached_volume_ids"] == ["vol-a", "vol-b"]
        assert "AWS-14" not in drafts  # the volumes are not separate findings

    def test_aws18_recently_stopped_or_volumeless_instance_is_not_aws18(self) -> None:
        assert (
            adapt(
                orphan("ec2_instance_stopped", "i-2", 0.8, stopped_days=10),
                orphan("ec2_instance_stopped", "i-3", 0.0, stopped_days=90),
            )
            == {}
        )

    def test_aws19_oversized_instance(self) -> None:
        item = orphan(
            "ec2_instance_oversized",
            "i-4",
            30.0,
            instance_type="m5.xlarge",
            recommended_type="m5.large",
            current_monthly_cost=140.16,
            monthly_savings=70.08,
            avg_cpu_30d=9.5,
            tags={"Environment": "production"},
        )
        [draft] = adapt(item)["AWS-19"]
        assert draft.monthly_cost.amount == Decimal("140.16")
        assert draft.monthly_saving.amount == Decimal("70.08")
        assert draft.resource.tags == {"Environment": "production"}
        assert "--instance-type Value=m5.large" in draft.fix_guidance.cli
        assert draft.fix_guidance.reversible is True

    def test_aws19_no_smaller_size_is_not_aws19(self) -> None:
        item = orphan(
            "ec2_instance_oversized",
            "i-5",
            0,
            instance_type="t3.nano",
            recommended_type="t3.nano",
            current_monthly_cost=3.8,
            monthly_savings=0,
        )
        assert adapt(item) == {}

    def test_aws19_idle_and_oversized_same_instance_is_one_draft(self) -> None:
        drafts = adapt(
            orphan(
                "ec2_instance_oversized",
                "i-6",
                instance_type="m5.large",
                recommended_type="m5.medium",
                current_monthly_cost=70,
                monthly_savings=35,
            ),
            orphan("ec2_instance_idle_running", "i-6", 70.0, avg_cpu_percent=0.4),
        )["AWS-19"]
        [draft] = drafts
        assert draft.monthly_saving.amount == Decimal("70.00")  # stopping saves more

    def test_aws20_is_declared_but_never_emitted(self) -> None:
        assert any(spec.id == "AWS-20" for spec in AWS_FINOPS_CONTROLS)
        assert "AWS-20" not in CONTROL_SOURCES
        assert "AWS-20" not in adapt(unattached_volume())

    def test_unmapped_legacy_types_are_ignored(self) -> None:
        assert (
            adapt(orphan("nat_gateway", "nat-1"), orphan("ebs_volume_gp2_migration", "vol-9")) == {}
        )


class TestFixGuidance:
    def test_every_control_cli_is_prefilled_with_id_and_region(self) -> None:
        drafts = adapt(
            unattached_volume("vol-0real"),
            orphan("elastic_ip_unassociated", "eipalloc-real", public_ip="203.0.113.7"),
            orphan(
                "ebs_snapshot_orphaned", "snap-real", orphan_type="volume_deleted", age_days=100
            ),
            orphan("load_balancer", "lb-real", type="classic", orphan_type="no_listeners"),
            orphan("ec2_instance_stopped", "i-stopped", 1.0, stopped_days=40),
            orphan("ec2_instance_idle_running", "i-idle", 20.0),
        )
        expected = {
            "AWS-14": "vol-0real",
            "AWS-15": "eipalloc-real",
            "AWS-16": "snap-real",
            "AWS-17": "lb-real",
            "AWS-18": "i-stopped",
            "AWS-19": "i-idle",
        }
        for control_id, resource_id in expected.items():
            [draft] = drafts[control_id]
            guidance = draft.fix_guidance
            assert resource_id in guidance.cli
            assert f"--region {REGION}" in guidance.cli
            assert guidance.summary_en and guidance.summary_fr and guidance.why_fr
            if not guidance.reversible:
                assert guidance.prerequisites

    def test_customer_values_cannot_inject_shell(self) -> None:
        hostile = orphan(
            "load_balancer", "web; rm -rf ~", type="classic", orphan_type="no_listeners"
        )
        [draft] = adapt(hostile)["AWS-17"]
        assert "'web; rm -rf ~'" in draft.fix_guidance.cli

    def test_eip_on_stopped_instance_explains_disassociation(self) -> None:
        item = orphan(
            "elastic_ip_unassociated",
            "eipalloc-9",
            orphan_type="associated_stopped_instance",
            associated_instance_id="i-9",
        )
        [draft] = adapt(item)["AWS-15"]
        assert "disassociate-address" in draft.fix_guidance.prerequisites[0]


# --- persistence through the engine ----------------------------------------


async def _sync(db: AsyncSession, tenant: Any, orphans: list[OrphanResourceData], **kw: Any) -> Any:
    params: dict[str, Any] = {
        "account": tenant.account,
        "scan_id": None,
        "orphans": orphans,
        "regions_scanned": [REGION],
        "incomplete_scans": set(),
        "fx": FX,
    }
    params.update(kw)
    return await sync_aws_legacy_findings(db, **params)


async def _findings(db: AsyncSession) -> list[Finding]:
    return list((await db.execute(select(Finding))).scalars().all())


class TestSync:
    async def test_waste_and_optimization_land_in_findings(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        oversized = orphan(
            "ec2_instance_oversized",
            "i-1",
            instance_type="m5.large",
            recommended_type="m5.medium",
            current_monthly_cost=70,
            monthly_savings=35,
        )
        result = await _sync(db_session, tenant, [unattached_volume(), oversized], now=T0)

        assert result.stored == {"AWS-14": 1, "AWS-19": 1}
        by_control = {f.control_id: f for f in await _findings(db_session)}
        assert by_control["AWS-14"].action_type == "delete"
        assert by_control["AWS-19"].action_type == "optimize"
        assert by_control["AWS-19"].currency == "USD"
        # The whole catalogue is declared, AWS-20 included.
        controls = (await db_session.execute(select(Control.id))).scalars().all()
        assert {f"AWS-{n}" for n in range(14, 21)} <= set(controls)

    async def test_same_problem_scanned_twice_is_one_finding(
        self, db_session: AsyncSession
    ) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await _sync(db_session, tenant, [unattached_volume()], now=T0)
        await _sync(db_session, tenant, [unattached_volume()], now=T1)

        [finding] = await _findings(db_session)
        assert finding.first_seen_at == T0
        assert finding.last_seen_at == T1

    async def test_gone_problem_is_resolved_and_saving_realized(
        self, db_session: AsyncSession
    ) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await _sync(db_session, tenant, [unattached_volume()], now=T0)
        result = await _sync(db_session, tenant, [], now=T1)

        assert result.resolved == {"AWS-14": 1}
        [finding] = await _findings(db_session)
        assert finding.status == FindingStatus.RESOLVED.value
        ledger = (await db_session.execute(select(SavingsLedger))).scalar_one()
        assert ledger.realized_at == T1
        assert ledger.amount == Decimal("8.0000")

    async def test_incomplete_legacy_scan_resolves_nothing(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await _sync(db_session, tenant, [unattached_volume()], now=T0)
        await _sync(
            db_session, tenant, [], incomplete_scans={("scan_unattached_volumes", REGION)}, now=T1
        )

        [finding] = await _findings(db_session)
        assert finding.status == FindingStatus.OPEN.value

    async def test_region_not_scanned_resolves_nothing(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        await _sync(db_session, tenant, [unattached_volume()], now=T0)
        await _sync(db_session, tenant, [], regions_scanned=["us-east-1"], now=T1)

        [finding] = await _findings(db_session)
        assert finding.status == FindingStatus.OPEN.value

    async def test_account_without_organization_is_skipped(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        tenant.account.organization_id = None
        result = await _sync(db_session, tenant, [unattached_volume()])

        assert result.skipped_reason == "no_organization"
        assert await _findings(db_session) == []

    async def test_other_tenant_findings_are_never_resolved(self, db_session: AsyncSession) -> None:
        a = await make_tenant(db_session, "a@example.com")
        b = await make_tenant(db_session, "b@example.com")
        await _sync(db_session, a, [unattached_volume()], now=T0)
        await _sync(db_session, b, [], now=T1)

        [finding] = await _findings(db_session)
        assert finding.organization_id == a.organization.id
        assert finding.status == FindingStatus.OPEN.value

    async def test_safe_sync_swallows_errors(self, db_session: AsyncSession) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        bad = orphan("ebs_volume_unattached", "vol-x", -1, orphan_type="unattached")
        bad.resource_metadata = None  # type: ignore[assignment]

        result = await sync_aws_legacy_findings_safely(
            db_session,
            account=tenant.account,
            scan_id=None,
            orphans=[bad],
            regions_scanned=[REGION],
            incomplete_scans=set(),
            fx=FX,
        )

        assert result is None
        count = (await db_session.execute(select(func.count()).select_from(Finding))).scalar_one()
        assert count == 0
