"""Free / paid boundary (master plan, section 11).

The answer comes from a capability of the plan, ``has_finding_details``, never
from a plan name, a price or a date. The plan is the one of the organization,
read on its owners, so every member of an organization sees the same thing.
"""

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, status
from sqlalchemy import ColumnElement, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_current_org
from app.core.database import get_db
from app.domain.enums import MemberRole
from app.models.organization import Member, Organization
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.schemas.paywall import PaywallContext
from app.services.organizations import EDITOR_ROLES, get_membership


async def _organization_has(
    db: AsyncSession, organization_id: uuid.UUID, *capabilities: ColumnElement[bool]
) -> bool:
    """Whether one active subscription of an owner carries all these capabilities.

    No subscription, or none active, means no: the default is always closed.
    """
    result = await db.execute(
        select(UserSubscription.id)
        .join(Member, Member.user_id == UserSubscription.user_id)
        .join(SubscriptionPlan, SubscriptionPlan.id == UserSubscription.plan_id)
        .where(
            Member.organization_id == organization_id,
            Member.role == MemberRole.OWNER.value,
            UserSubscription.status == "active",
            *capabilities,
        )
        .limit(1)
    )
    return result.first() is not None


async def organization_has_finding_details(db: AsyncSession, organization_id: uuid.UUID) -> bool:
    return await _organization_has(
        db, organization_id, SubscriptionPlan.has_finding_details.is_(True)
    )


async def organization_has_chat_alerts(db: AsyncSession, organization_id: uuid.UUID) -> bool:
    """Alerts in Slack and Teams. An alert names a finding: it needs the details too."""
    return await _organization_has(
        db,
        organization_id,
        SubscriptionPlan.has_finding_details.is_(True),
        SubscriptionPlan.has_chat_alerts.is_(True),
    )


async def get_paywall_context(
    organization: Annotated[Organization, Depends(get_current_org)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> PaywallContext:
    """Paywall state of the current organization.

    Never refuses: endpoints branch between the paid and the free response.
    """
    return PaywallContext(
        can_view_details=await organization_has_finding_details(db, organization.id)
    )


async def require_finding_details(
    current_user: Annotated[User, Depends(get_current_active_user)],
    organization: Annotated[Organization, Depends(get_current_org)],
    paywall: Annotated[PaywallContext, Depends(get_paywall_context)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> User:
    """Refuse changes to resource records on a free plan, and to viewers.

    Raises:
        HTTPException: 403 without the capability, or without an editor role.
    """
    if not paywall.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Managing resource status requires a paid plan.",
        )
    member = await get_membership(db, organization.id, current_user.id)
    if member is None or member.role not in EDITOR_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your role cannot change resources.",
        )
    return current_user
