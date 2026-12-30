"""Builders shared by the alert tests."""

from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import persist_drafts
from app.domain.enums import MemberRole
from app.models.cloud_account import CloudAccount
from app.models.finding import Finding
from app.models.notification import NotificationDelivery
from app.models.organization import ManagedClient, Member, Organization
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.notifications.channels.base import DeliveryError
from app.notifications.content import Message
from tests.factories import FX, PUBLIC_BUCKET, Tenant, add_controls, make_tenant, volume_draft

NOW = datetime(2027, 1, 11, 8, 0)  # a Monday


class FakeChannel:
    """Keeps the messages instead of sending them."""

    def __init__(self, broken: bool = False) -> None:
        self.sent: list[tuple[str, Message]] = []
        self.broken = broken

    async def send(self, address: str, message: Message) -> None:
        if self.broken:
            raise DeliveryError("down")
        self.sent.append((address, message))

    @property
    def addresses(self) -> list[str]:
        return sorted(address for address, _ in self.sent)


async def paid_plan(db: AsyncSession) -> SubscriptionPlan:
    found = await db.execute(select(SubscriptionPlan).where(SubscriptionPlan.name == "starter"))
    plan = found.scalar_one_or_none()
    if plan is None:
        plan = SubscriptionPlan(
            name="starter",
            display_name="Starter",
            price_monthly=Decimal("149"),
            has_finding_details=True,
        )
        db.add(plan)
        await db.flush()
    return plan


async def paid_tenant(db: AsyncSession, email: str) -> Tenant:
    tenant = await make_tenant(db, email)
    plan = await paid_plan(db)
    db.add(UserSubscription(user_id=tenant.user.id, plan_id=plan.id, status="active"))
    await db.commit()
    return tenant


async def demo_tenant(db: AsyncSession) -> Tenant:
    """A paid demo organization with one critical finding."""
    user = User(email="demo@example.com", hashed_password="x", is_active=True, email_verified=True)
    organization = Organization(name="Demo", is_demo=True)
    db.add_all([user, organization])
    await db.flush()
    client = ManagedClient(organization_id=organization.id, name="Default", is_default=True)
    account = CloudAccount(
        user_id=user.id,
        organization_id=organization.id,
        provider="aws",
        account_name="demo",
        account_identifier="123456789012",
        connection_method="role",
        is_demo=True,
    )
    plan = await paid_plan(db)
    db.add_all(
        [
            Member(organization_id=organization.id, user_id=user.id, role=MemberRole.OWNER.value),
            UserSubscription(user_id=user.id, plan_id=plan.id, status="active"),
            client,
            account,
        ]
    )
    await db.flush()
    tenant = Tenant(user=user, organization=organization, client=client, account=account)
    await add_controls(db, PUBLIC_BUCKET)
    context = tenant.context(is_demo=True)
    await persist_drafts(db, context, PUBLIC_BUCKET, [volume_draft()], FX, now=NOW)
    await db.commit()
    return tenant


async def add_member(
    db: AsyncSession, tenant: Tenant, email: str, role: MemberRole = MemberRole.VIEWER
) -> User:
    user = User(email=email, hashed_password="x", is_active=True, email_verified=True)
    db.add(user)
    await db.flush()
    db.add(Member(organization_id=tenant.organization.id, user_id=user.id, role=role.value))
    await db.commit()
    return user


async def found(db: AsyncSession, tenant: Tenant, *owners: str, start: int = 0) -> list[Finding]:
    """One critical finding per owner tag, as a scan stores it."""
    await add_controls(db, PUBLIC_BUCKET)
    drafts = [
        volume_draft(f"bucket-{n}", str(n + 1), tags={"Owner": owner} if owner else None)
        for n, owner in enumerate(owners, start)
    ]
    findings = await persist_drafts(db, tenant.context(), PUBLIC_BUCKET, drafts, FX, now=NOW)
    await db.commit()
    return findings


async def deliveries(db: AsyncSession) -> list[NotificationDelivery]:
    result = await db.execute(
        select(NotificationDelivery)
        .order_by(NotificationDelivery.created_at, NotificationDelivery.id)
        .execution_options(populate_existing=True)
    )
    return list(result.scalars().all())
