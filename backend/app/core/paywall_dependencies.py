"""Free / paid boundary (master plan, section 11).

The answer comes from a capability of the plan, ``has_finding_details``, never
from a plan name, a price or a date. The plan is the one of the organization,
read on its owners, so every member of an organization sees the same thing.
"""

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_current_org
from app.core.database import get_db
from app.domain.enums import MemberRole
from app.models.organization import Member, Organization
from app.models.subscription_plan import SubscriptionPlan
from app.models.user import User
from app.models.user_subscription import UserSubscription
from app.schemas.paywall import PaywallContext


async def organization_has_finding_details(db: AsyncSession, organization_id: uuid.UUID) -> bool:
    """Whether an active subscription of an owner carries the capability.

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
            SubscriptionPlan.has_finding_details.is_(True),
        )
        .limit(1)
    )
    return result.first() is not None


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
    paywall: Annotated[PaywallContext, Depends(get_paywall_context)],
) -> User:
    """Refuse changes to resource records (PATCH, DELETE) on a free plan.

    Raises:
        HTTPException: 403 when the plan does not carry the capability.
    """
    if not paywall.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Managing resource status requires a paid plan.",
        )
    return current_user
