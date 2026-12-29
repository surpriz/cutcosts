"""Create, rebuild or delete the demo organization (V0-16).

The only place that creates demo data. Everything it writes belongs to one
organization flagged ``is_demo``; the database refuses a demo row without the
flag, and a real row inside the demo organization. No cloud API is called:
the AWS account, the Azure subscription, their resources and bills are made up.

    export DEMO_USER_PASSWORD=...            # never on the command line
    python scripts/seed_demo.py              # create; refuses if it exists
    python scripts/seed_demo.py --reset      # delete, then create again
    python scripts/seed_demo.py --paid       # show the paid view (no Stripe)
    python scripts/seed_demo.py --refresh    # rebuild with today's dates, same sign-in
    python scripts/seed_demo.py --delete

``--refresh`` runs every night. It needs no password and does nothing when
there is no demo organization, so it never creates the first one.

It writes to the database of ``DATABASE_URL``.
"""

import argparse
import asyncio
import os
import sys
import uuid
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import delete, select  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession  # noqa: E402

from app.checks.aws.encryption import UnencryptedStorageCheck  # noqa: E402
from app.checks.aws.finops import AWS_FINOPS_CONTROLS  # noqa: E402
from app.checks.aws.iam import ConsoleUserWithoutMfaCheck  # noqa: E402
from app.checks.aws.legacy_adapter import adapt_aws_orphans  # noqa: E402
from app.checks.aws.s3_public import PublicS3Bucket  # noqa: E402
from app.checks.aws.security_groups import OpenDatabasePort  # noqa: E402
from app.checks.azure import fix_guidance as azure_guidance  # noqa: E402
from app.checks.azure.common import resource_ref  # noqa: E402
from app.checks.azure.disk_exports import DiskExportLink  # noqa: E402
from app.checks.azure.finops import (  # noqa: E402
    UNATTACHED_DISK,
    UNDERUSED_VM,
    UNUSED_PUBLIC_IP,
)
from app.checks.azure.storage import PublicBlobContainer  # noqa: E402
from app.checks.azure.vm_sizing import Usage, VmSize  # noqa: E402
from app.checks.engine import (  # noqa: E402
    CheckContext,
    ControlSpec,
    FindingDraft,
    ResourceRef,
    persist_drafts,
    sync_control_specs,
)
from app.checks.engine.base import ENGINE_VERSION  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.security import get_password_hash  # noqa: E402
from app.domain.enums import (  # noqa: E402
    ConnectionMethod,
    ConnectionStatus,
    DowntimeRisk,
    MemberRole,
    OrganizationType,
)
from app.domain.findings_service import resolve_missing, utcnow  # noqa: E402
from app.domain.fix_guidance import FixGuidance  # noqa: E402
from app.domain.money import FxRates, Money  # noqa: E402
from app.domain.report import REPORT_LOCALES, SCORE_MONTHS, last_closed  # noqa: E402
from app.models.cloud_account import CloudAccount  # noqa: E402
from app.models.cloud_bill import CloudBill  # noqa: E402
from app.models.organization import ManagedClient, Member, Organization  # noqa: E402
from app.models.orphan_resource import OrphanResource  # noqa: E402
from app.models.scan import Scan, ScanStatus  # noqa: E402
from app.models.subscription_plan import SubscriptionPlan  # noqa: E402
from app.models.user import User  # noqa: E402
from app.models.user_subscription import UserSubscription  # noqa: E402
from app.providers.base import OrphanResourceData  # noqa: E402
from app.services.cloud_bills import last_closed_month  # noqa: E402
from app.services.executive_report import build_report, request_report  # noqa: E402
from app.services.health_score import store_health_score  # noqa: E402
from app.services.organizations import demo_user_ids  # noqa: E402

DEFAULT_EMAIL = "demo@cutcosts.tech"
MIN_PASSWORD_LENGTH = 12
ORGANIZATION_NAME = "Demo - Acme"
ACCOUNT_NAME = "Demo account"
ACCOUNT_ID = "123456789012"  # the example account id of the AWS documentation
REGION = "eu-west-3"
MONTHLY_BILL = Decimal("8400")
CURRENCY = "USD"
AZURE_ACCOUNT_NAME = "Demo subscription"
AZURE_SUBSCRIPTION = "00000000-0000-4000-8000-000000000000"
AZURE_REGION = "francecentral"
AZURE_MONTHLY_BILL = Decimal("3100")
AZURE_CURRENCY = "EUR"

_PROD = {"Environment": "production", "Owner": "platform@acme.example"}
_STAGING = {"Environment": "staging", "Owner": "data@acme.example"}


class DemoSeedError(RuntimeError):
    """The demo organization cannot be created or deleted."""


def _orphans() -> list[OrphanResourceData]:
    """Waste, in the shape the AWS scanner reports it."""

    def orphan(kind: str, rid: str, name: str, cost: float, **meta: object) -> OrphanResourceData:
        return OrphanResourceData(kind, rid, name, REGION, cost, dict(meta))

    return [
        orphan(
            "ebs_volume_unattached",
            "vol-0demo0000000001",
            "old-analytics-data",
            186.0,
            orphan_type="unattached",
            age_days=214,
            size_gb=2000,
            tags=_PROD,
        ),
        orphan(
            "ebs_volume_unattached",
            "vol-0demo0000000002",
            "staging-import",
            46.5,
            orphan_type="unattached",
            age_days=97,
            size_gb=500,
            tags=_STAGING,
        ),
        orphan(
            "ebs_snapshot_orphaned",
            "snap-0demo000000001",
            "backup-legacy-crm",
            31.8,
            orphan_type="volume_deleted",
            age_days=402,
        ),
        orphan(
            "load_balancer",
            f"arn:aws:elasticloadbalancing:{REGION}:{ACCOUNT_ID}:loadbalancer/app/demo-old-api/1",
            "demo-old-api",
            22.4,
            orphan_type="no_healthy_targets",
            type="application",
            healthy_target_count=0,
            tags=_PROD,
        ),
        orphan(
            "ec2_instance_oversized",
            "i-0demo00000000001",
            "reporting-worker",
            163.5,  # the scanner reports the saving here, not the whole cost
            instance_type="m5.2xlarge",
            recommended_type="m5.xlarge",
            current_monthly_cost=327.0,
            monthly_savings=163.5,
            avg_cpu_30d=7.4,
            tags=_PROD,
        ),
        orphan(
            "ec2_instance_stopped",
            "i-0demo00000000002",
            "migration-2025",
            58.0,
            stopped_days=133,
            tags=_STAGING,
        ),
    ]


def _fixed_elastic_ip() -> OrphanResourceData:
    """Found by an earlier scan, gone since: a realized saving."""
    return OrphanResourceData(
        "elastic_ip_unassociated",
        "eipalloc-0demo0001",
        "old-vpn",
        REGION,
        3.65,
        {"public_ip": "192.0.2.10"},
    )


def _fixed_waste() -> list[tuple[int, OrphanResourceData]]:
    """Waste removed over the last months: (month of the history, resource)."""

    def gone(month: int, kind: str, rid: str, name: str, cost: float, **meta: object) -> Any:
        return month, OrphanResourceData(kind, rid, name, REGION, cost, dict(meta))

    return [
        gone(
            1,
            "ebs_volume_unattached",
            "vol-0demo0000000003",
            "crm-before-migration",
            279.0,
            orphan_type="unattached",
            age_days=120,
            size_gb=3000,
            tags=_PROD,
        ),
        gone(
            3,
            "ec2_instance_stopped",
            "i-0demo00000000003",
            "old-build-server",
            214.0,
            stopped_days=64,
            tags=_STAGING,
        ),
        gone(
            5,
            "ebs_volume_unattached",
            "vol-0demo0000000004",
            "video-archive",
            242.0,
            orphan_type="unattached",
            age_days=95,
            size_gb=2600,
            tags=_PROD,
        ),
        (5, _fixed_elastic_ip()),
    ]


def _risk(resource: ResourceRef, evidence: dict[str, object], fix: FixGuidance) -> FindingDraft:
    zero = Money.zero(CURRENCY)
    return FindingDraft(resource, zero, zero, evidence, fix)


def _flaws() -> list[tuple[ControlSpec, FindingDraft]]:
    return [
        (
            PublicS3Bucket.spec,
            _risk(
                ResourceRef("acme-demo-exports", "s3_bucket", REGION, "acme-demo-exports", _PROD),
                {"public_through": "bucket policy"},
                FixGuidance(
                    summary_en="Block public access on the S3 bucket acme-demo-exports.",
                    summary_fr="Bloquer l'accès public au bucket S3 acme-demo-exports.",
                    why_en="Anyone on the Internet can read this bucket.",
                    why_fr="N'importe qui sur Internet peut lire ce bucket.",
                    cli=(
                        "aws s3api put-public-access-block --bucket acme-demo-exports "
                        f"--region {REGION} --public-access-block-configuration "
                        "BlockPublicAcls=true,IgnorePublicAcls=true,"
                        "BlockPublicPolicy=true,RestrictPublicBuckets=true"
                    ),
                    downtime_risk=DowntimeRisk.LOW,
                    reversible=True,
                ),
            ),
        ),
        (
            OpenDatabasePort.spec,
            _risk(
                ResourceRef("sg-0demo000000001", "security_group", REGION, "staging-db", _STAGING),
                {"open_ports": [5432], "source": "0.0.0.0/0"},
                FixGuidance(
                    summary_en="Close port 5432 to the Internet on sg-0demo000000001.",
                    summary_fr="Fermer le port 5432 à Internet sur sg-0demo000000001.",
                    why_en="A database reachable from the Internet is attacked within hours.",
                    why_fr="Une base joignable depuis Internet est attaquée en quelques heures.",
                    cli=(
                        "aws ec2 revoke-security-group-ingress --group-id sg-0demo000000001 "
                        f"--protocol tcp --port 5432 --cidr 0.0.0.0/0 --region {REGION}"
                    ),
                    downtime_risk=DowntimeRisk.MEDIUM,
                    reversible=True,
                ),
            ),
        ),
        (
            ConsoleUserWithoutMfaCheck.spec,
            _risk(
                ResourceRef(
                    f"arn:aws:iam::{ACCOUNT_ID}:user/demo-contractor",
                    "iam_user",
                    None,
                    "contractor",
                ),
                {"password_enabled": True, "mfa_active": False},
                FixGuidance(
                    summary_en="Remove the console password of IAM user demo-contractor.",
                    summary_fr="Supprimer le mot de passe console de demo-contractor.",
                    why_en="A stolen password is enough to sign in without MFA.",
                    why_fr="Sans MFA, un mot de passe volé suffit pour se connecter.",
                    cli="aws iam delete-login-profile --user-name demo-contractor",
                    downtime_risk=DowntimeRisk.LOW,
                    reversible=True,
                ),
            ),
        ),
        (
            # Same volume as the first waste item: deleting it closes this flaw too.
            UnencryptedStorageCheck.spec,
            _risk(
                ResourceRef(
                    "vol-0demo0000000001", "ebs_volume", REGION, "old-analytics-data", _PROD
                ),
                {"encrypted": False},
                FixGuidance(
                    summary_en="Replace the volume vol-0demo0000000001 with an encrypted copy.",
                    summary_fr="Remplacer le volume vol-0demo0000000001 par une copie chiffrée.",
                    why_en="Its data can be read by anyone who gets a copy of the volume.",
                    why_fr="Quiconque obtient une copie du volume peut lire ses données.",
                    cli=(
                        "aws ec2 create-snapshot --volume-id vol-0demo0000000001 "
                        f"--region {REGION}"
                    ),
                    downtime_risk=DowntimeRisk.LOW,
                    reversible=True,
                ),
            ),
        ),
    ]


def _fixed_flaws() -> list[tuple[int, ControlSpec, FindingDraft]]:
    """Flaws closed over the last months: (month of the history, control, draft)."""
    port, user = _flaws()[1:3]
    group = ResourceRef("sg-0demo000000002", "security_group", REGION, "orders-db", _PROD)
    member = ResourceRef(
        f"arn:aws:iam::{ACCOUNT_ID}:user/demo-former-admin", "iam_user", None, "former-admin"
    )
    return [
        (2, port[0], replace(port[1], resource=group)),
        (4, user[0], replace(user[1], resource=member)),
    ]


async def _create_tenant(
    db: AsyncSession, email: str, hashed_password: str, now: datetime
) -> tuple[User, ManagedClient, CloudAccount]:
    user = User(
        id=uuid.uuid4(),
        email=email,
        hashed_password=hashed_password,
        full_name="Demo",
        is_active=True,
        email_verified=True,
        email_scan_notifications=False,
    )
    organization = Organization(
        id=uuid.uuid4(),
        name=ORGANIZATION_NAME,
        type=OrganizationType.DIRECT.value,
        is_demo=True,
    )
    db.add_all([user, organization])
    await db.flush()
    client = ManagedClient(
        id=uuid.uuid4(), organization_id=organization.id, name=ORGANIZATION_NAME, is_default=True
    )
    db.add_all(
        [
            client,
            Member(organization_id=organization.id, user_id=user.id, role=MemberRole.OWNER.value),
        ]
    )
    await db.flush()
    account = CloudAccount(
        id=uuid.uuid4(),
        user_id=user.id,
        organization_id=organization.id,
        client_id=client.id,
        is_demo=True,
        provider="aws",
        account_name=ACCOUNT_NAME,
        account_identifier=ACCOUNT_ID,
        # No role, no ExternalId, no secret: there is nothing to connect to.
        connection_method=ConnectionMethod.ROLE.value,
        connection_status=ConnectionStatus.CONNECTED.value,
        billing_currency=CURRENCY,
        regions=[REGION],
        is_active=True,
        scheduled_scan_enabled=False,
        last_scan_at=now,
    )
    db.add(account)
    await db.flush()
    return user, client, account


def _azure_item(kind: str, name: str, tags: dict[str, str]) -> dict[str, Any]:
    """A resource as Azure lists it."""
    return {
        "id": (
            f"/subscriptions/{AZURE_SUBSCRIPTION}/resourceGroups/rg-demo/providers/{kind}/{name}"
        ),
        "name": name,
        "location": AZURE_REGION,
        "tags": tags,
    }


def _azure_drafts() -> list[tuple[ControlSpec, FindingDraft]]:
    """Waste and flaws of the made-up subscription, billed in euros."""
    disk = _azure_item("Microsoft.Compute/disks", "crm-old-data", _PROD)
    machine = _azure_item("Microsoft.Compute/virtualMachines", "erp-batch", _PROD)
    address = _azure_item("Microsoft.Network/publicIPAddresses", "ip-old-gateway", _STAGING)
    storage = _azure_item("Microsoft.Storage/storageAccounts", "acmedemomedia", _PROD)
    zero = Money.zero(AZURE_CURRENCY)
    disk_cost = Money(Decimal("124.50"), AZURE_CURRENCY)
    address_cost = Money(Decimal("3.40"), AZURE_CURRENCY)
    return [
        (
            UNATTACHED_DISK,
            FindingDraft(
                resource_ref(disk, "azure_disk"),
                disk_cost,
                disk_cost,
                {"disk_state": "Unattached", "size_gb": 1024, "sku": "Premium_LRS"},
                azure_guidance.unattached_disk(disk, AZURE_SUBSCRIPTION, None),
            ),
        ),
        (
            # Same disk: deleting it closes this flaw too.
            DiskExportLink.spec,
            FindingDraft(
                resource_ref(disk, "azure_disk"),
                disk_cost,
                zero,
                {"disk_state": "ActiveSAS"},
                FixGuidance(
                    summary_en="Revoke the download link of disk crm-old-data.",
                    summary_fr="Révoquer le lien de téléchargement du disque crm-old-data.",
                    why_en="Anyone who holds this link copies all the data without signing in.",
                    why_fr="Quiconque détient ce lien copie toutes les données sans se connecter.",
                    cli=(
                        "az disk revoke-access --name crm-old-data --resource-group rg-demo "
                        f"--subscription {AZURE_SUBSCRIPTION}"
                    ),
                    downtime_risk=DowntimeRisk.LOW,
                    reversible=True,
                ),
            ),
        ),
        (
            UNDERUSED_VM,
            FindingDraft(
                resource_ref(machine, "azure_vm"),
                Money(Decimal("302.00"), AZURE_CURRENCY),
                Money(Decimal("151.00"), AZURE_CURRENCY),
                {"average_cpu": 6.1, "peak_cpu": 24.0},
                azure_guidance.underused_vm(
                    machine,
                    AZURE_SUBSCRIPTION,
                    VmSize("Standard_D8s_v5", 8, 32, 16, 4),
                    VmSize("Standard_D4s_v5", 4, 16, 8, 2),
                    Usage(hours=720, average_cpu=6.1, peak_cpu=24.0, lowest_free_memory_gb=21.0),
                ),
            ),
        ),
        (
            UNUSED_PUBLIC_IP,
            FindingDraft(
                resource_ref(address, "azure_public_ip"),
                address_cost,
                address_cost,
                {"ip_address": "192.0.2.20", "sku": "Standard", "allocation": "Static"},
                azure_guidance.unused_public_ip(address, AZURE_SUBSCRIPTION, "192.0.2.20"),
            ),
        ),
        (
            PublicBlobContainer.spec,
            FindingDraft(
                resource_ref(storage, "storage_account"),
                zero,
                zero,
                {"public_containers": ["exports"]},
                FixGuidance(
                    summary_en="Block public access on the storage account acmedemomedia.",
                    summary_fr="Bloquer l'accès public au compte de stockage acmedemomedia.",
                    why_en="Anyone on the Internet can read the container exports.",
                    why_fr="N'importe qui sur Internet peut lire le conteneur exports.",
                    cli=(
                        "az storage account update --name acmedemomedia --resource-group rg-demo "
                        f"--subscription {AZURE_SUBSCRIPTION} --allow-blob-public-access false"
                    ),
                    downtime_risk=DowntimeRisk.LOW,
                    reversible=True,
                ),
            ),
        ),
    ]


async def _add_azure(
    db: AsyncSession,
    user: User,
    client: ManagedClient,
    fx: FxRates,
    now: datetime,
    first_seen: datetime,
) -> None:
    """A second account on another cloud, in another currency. Flushes."""
    account = CloudAccount(
        id=uuid.uuid4(),
        user_id=user.id,
        organization_id=client.organization_id,
        client_id=client.id,
        is_demo=True,
        provider="azure",
        account_name=AZURE_ACCOUNT_NAME,
        account_identifier=AZURE_SUBSCRIPTION,
        connection_method=ConnectionMethod.APP_CONSENT.value,
        connection_status=ConnectionStatus.CONNECTED.value,
        billing_currency=AZURE_CURRENCY,
        regions=[AZURE_REGION],
        is_active=True,
        scheduled_scan_enabled=False,
        last_scan_at=now,
    )
    db.add(account)
    await db.flush()

    drafts = _azure_drafts()
    waste = [
        OrphanResourceData(
            draft.resource.resource_type,
            draft.resource.resource_id,
            draft.resource.name,
            AZURE_REGION,
            float(draft.monthly_saving.amount),
            {"tags": draft.resource.tags},
        )
        for _, draft in drafts
        if draft.monthly_saving.amount > 0
    ]
    scan = await _create_scan(db, account, waste, now)
    context = CheckContext(
        organization_id=account.organization_id,
        cloud_account_id=account.id,
        provider="azure",
        account_identifier=AZURE_SUBSCRIPTION,
        account_name=AZURE_ACCOUNT_NAME,
        billing_currency=AZURE_CURRENCY,
        client_id=client.id,
        scan_id=scan.id,
        is_demo=True,
    )
    await sync_control_specs(db, (spec for spec, _ in drafts))
    for at in (first_seen, now):
        for spec, draft in drafts:
            await persist_drafts(db, context, spec, [draft], fx, at)
    db.add(
        CloudBill(
            organization_id=account.organization_id,
            cloud_account_id=account.id,
            month=last_closed_month(now.date()),
            amount=AZURE_MONTHLY_BILL,
            currency=AZURE_CURRENCY,
            fetched_at=now,
        )
    )
    await db.flush()


async def _create_scan(
    db: AsyncSession, account: CloudAccount, orphans: list[OrphanResourceData], at: datetime
) -> Scan:
    scan = Scan(
        id=uuid.uuid4(),
        cloud_account_id=account.id,
        is_demo=True,
        status=ScanStatus.COMPLETED.value,
        engine_version=ENGINE_VERSION,
        total_resources_scanned=len(orphans),
        orphan_resources_found=len(orphans),
        estimated_monthly_waste=round(sum(o.estimated_monthly_cost for o in orphans), 2),
        started_at=at - timedelta(minutes=4),
        completed_at=at,
        created_at=at - timedelta(minutes=4),
    )
    db.add(scan)
    await db.flush()
    # Legacy table, still read by the dashboard and the waste screens.
    db.add_all(
        OrphanResource(
            scan_id=scan.id,
            cloud_account_id=account.id,
            resource_type=o.resource_type,
            resource_id=o.resource_id,
            resource_name=o.resource_name,
            region=o.region,
            estimated_monthly_cost=o.estimated_monthly_cost,
            resource_metadata=o.resource_metadata,
        )
        for o in orphans
    )
    await db.flush()
    return scan


async def _subscribe(db: AsyncSession, user: User, now: datetime) -> None:
    """Give the demo user a paid plan, without Stripe."""
    plan = (
        await db.execute(
            select(SubscriptionPlan)
            .where(
                SubscriptionPlan.is_active.is_(True),
                SubscriptionPlan.has_finding_details.is_(True),
            )
            .order_by(SubscriptionPlan.price_monthly)
            .limit(1)
        )
    ).scalar_one_or_none()
    if plan is None:
        raise DemoSeedError("No paid plan in the database")
    db.add(
        UserSubscription(
            user_id=user.id, plan_id=plan.id, status="active", current_period_start=now
        )
    )
    await db.flush()


async def seed_demo(
    db: AsyncSession,
    *,
    email: str,
    password: str,
    fx: FxRates,
    paid: bool = False,
    now: datetime | None = None,
) -> Organization:
    """Create the demo organization and everything in it. Flushes."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise DemoSeedError(f"The password needs at least {MIN_PASSWORD_LENGTH} characters")
    return await _build(
        db, email=email, hashed_password=get_password_hash(password), fx=fx, paid=paid, now=now
    )


async def _build(
    db: AsyncSession,
    *,
    email: str,
    hashed_password: str,
    fx: FxRates,
    paid: bool,
    now: datetime | None,
) -> Organization:
    if (await db.execute(select(User.id).where(User.email == email))).first():
        raise DemoSeedError(f"A user already has the address {email}")

    current = now or utcnow()
    # The story starts six closed months ago, so the report has an evolution.
    closed = last_closed(current)
    months = [closed.shift(i - SCORE_MONTHS + 1) for i in range(SCORE_MONTHS)]
    start = months[0].start + timedelta(days=2)
    user, client, account = await _create_tenant(db, email, hashed_password, current)
    if paid:
        await _subscribe(db, user, current)

    flaws = _flaws()
    fixed_waste, fixed_flaws = _fixed_waste(), _fixed_flaws()
    await sync_control_specs(db, (*AWS_FINOPS_CONTROLS, *(spec for spec, _ in flaws)))
    specs = {spec.id: spec for spec in AWS_FINOPS_CONTROLS}

    async def store(
        orphans: list[OrphanResourceData],
        risks: list[tuple[ControlSpec, FindingDraft]],
        at: datetime,
    ) -> None:
        """What a complete scan of the AWS account does: store, then resolve."""
        scan = await _create_scan(db, account, orphans, at)
        context = CheckContext(
            organization_id=account.organization_id,
            cloud_account_id=account.id,
            provider="aws",
            account_identifier=ACCOUNT_ID,
            account_name=ACCOUNT_NAME,
            billing_currency=CURRENCY,
            regions=(REGION,),
            client_id=client.id,
            scan_id=scan.id,
            is_demo=True,
        )
        drafts = [
            (specs[control_id], draft)
            for control_id, found in adapt_aws_orphans(orphans, ACCOUNT_ID).items()
            for draft in found
        ]
        keys: set[str] = set()
        for spec, draft in [*drafts, *risks]:
            keys.update(
                f.dedup_key for f in await persist_drafts(db, context, spec, [draft], fx, at)
            )
        await resolve_missing(
            db,
            organization_id=account.organization_id,
            cloud_account_id=account.id,
            seen_dedup_keys=keys,
            control_ids=[*specs, *(spec.id for spec, _ in flaws)],
            scan_complete=True,
            now=at,
        )

    async def scan_at(step: int, at: datetime) -> None:
        """The AWS account once everything fixed up to ``step`` is gone."""
        await store(
            [*_orphans(), *(orphan for month, orphan in fixed_waste if month > step)],
            [*flaws, *((spec, draft) for month, spec, draft in fixed_flaws if month > step)],
            at,
        )

    db.add(
        CloudBill(
            organization_id=account.organization_id,
            cloud_account_id=account.id,
            month=last_closed_month(current.date()),
            amount=MONTHLY_BILL,
            currency=CURRENCY,
            fetched_at=current,
        )
    )
    await db.flush()
    await scan_at(-1, start)
    await _add_azure(db, user, client, fx, current, start)
    for step, month in enumerate(months):
        at = month.end - timedelta(days=1)
        await scan_at(step, at)
        await store_health_score(db, client, fx, at)
    await scan_at(SCORE_MONTHS, current)
    await store_health_score(db, client, fx, current)

    organization = await db.get(Organization, account.organization_id)
    assert organization is not None
    for locale in REPORT_LOCALES:
        report, _ = await request_report(db, organization, client, closed, locale, current)
        await build_report(db, report, fx, current)
    return organization


async def delete_demo(db: AsyncSession) -> int:
    """Delete every demo organization with its users. Flushes.

    A user who also belongs to a real organization is kept.
    """
    in_real_organization = (
        select(Member.user_id)
        .join(Organization, Organization.id == Member.organization_id)
        .where(Organization.is_demo.is_(False))
    )
    user_ids = (
        (await db.execute(demo_user_ids().where(Member.user_id.not_in(in_real_organization))))
        .scalars()
        .all()
    )
    # Database cascades remove accounts, scans, findings, savings...
    deleted = await db.execute(
        delete(Organization).where(Organization.is_demo.is_(True)).returning(Organization.id)
    )
    count = len(deleted.all())
    await db.execute(delete(User).where(User.id.in_(user_ids)))
    await db.flush()
    db.expire_all()
    return count


async def refresh_demo(
    db: AsyncSession, *, fx: FxRates, now: datetime | None = None
) -> Organization | None:
    """Rebuild the demo with today's dates. Same address, password and plan. Flushes.

    Returns None, and changes nothing, when there is no demo organization.
    """
    owner = (
        await db.execute(
            select(User.id, User.email, User.hashed_password)
            .join(Member, Member.user_id == User.id)
            .join(Organization, Organization.id == Member.organization_id)
            .where(Organization.is_demo.is_(True), Member.role == MemberRole.OWNER.value)
            .order_by(Organization.created_at.desc())
            .limit(1)
        )
    ).one_or_none()
    if owner is None:
        return None
    paid = (
        await db.execute(
            select(UserSubscription.id)
            .join(SubscriptionPlan, SubscriptionPlan.id == UserSubscription.plan_id)
            .where(
                UserSubscription.user_id == owner.id,
                UserSubscription.status == "active",
                SubscriptionPlan.has_finding_details.is_(True),
            )
            .limit(1)
        )
    ).first() is not None
    await delete_demo(db)
    return await _build(
        db, email=owner.email, hashed_password=owner.hashed_password, fx=fx, paid=paid, now=now
    )


async def _run(args: argparse.Namespace) -> None:
    from app.core.database import AsyncSessionLocal, engine
    from app.services.fx_rates import current_fx_rates

    url = make_url(str(settings.DATABASE_URL))
    print(f"Database: {url.host}/{url.database}")
    try:
        # One transaction: a failed run leaves nothing behind.
        async with AsyncSessionLocal() as db, db.begin():
            if args.refresh:
                refreshed = await refresh_demo(db, fx=await current_fx_rates(db))
                print(f"Demo refreshed: {refreshed.id if refreshed else 'none to refresh'}")
                return
            if args.delete or args.reset:
                print(f"Demo organizations deleted: {await delete_demo(db)}")
            if not args.delete:
                organization = await seed_demo(
                    db,
                    email=args.email,
                    password=os.environ.get("DEMO_USER_PASSWORD", ""),
                    fx=await current_fx_rates(db),
                    paid=args.paid,
                )
                print(f"Demo organization {organization.id} created, sign in as {args.email}")
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create or delete the demo organization.")
    parser.add_argument("--email", default=DEFAULT_EMAIL)
    parser.add_argument("--paid", action="store_true", help="show the paid view, without Stripe")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--reset", action="store_true", help="delete, then create again")
    group.add_argument("--refresh", action="store_true", help="rebuild with today's dates")
    group.add_argument("--delete", action="store_true", help="delete only")
    try:
        asyncio.run(_run(parser.parse_args()))
    except DemoSeedError as exc:
        raise SystemExit(f"Error: {exc}") from exc


if __name__ == "__main__":
    main()
