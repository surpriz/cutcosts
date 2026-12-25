"""Read side of the priority actions, shared by the actions and findings routes."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import scoped
from app.domain.actions import ActionableFinding, PriorityAction, build_actions
from app.domain.enums import ACTIVE_FINDING_STATUSES, ActionType
from app.models.finding import Finding

# Actions a free account can see (master plan, section 11: 1 to 3).
FREE_PREVIEW_ACTIONS = 3


async def list_priority_actions(
    db: AsyncSession, organization_id: uuid.UUID, cloud_account_id: uuid.UUID | None = None
) -> list[PriorityAction]:
    """Every action of the organization, or of one account, highest priority first.

    A demo organization sees its demo findings. A real one cannot hold any: the
    database refuses it.
    """
    statement = scoped(
        select(Finding.id, Finding.resource_id, Finding.action_type, Finding.priority_score),
        Finding,
        organization_id,
    ).where(
        Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES]),
    )
    if cloud_account_id is not None:
        statement = statement.where(Finding.cloud_account_id == cloud_account_id)
    rows = (await db.execute(statement)).all()
    return build_actions(
        ActionableFinding(
            id=row.id,
            resource_pk=row.resource_id,
            action_type=ActionType(row.action_type),
            priority_score=row.priority_score,
        )
        for row in rows
    )


async def free_preview_finding_ids(db: AsyncSession, organization_id: uuid.UUID) -> list[uuid.UUID]:
    """Findings a free account may list: the ones its previewed actions lead with."""
    actions = await list_priority_actions(db, organization_id)
    return [action.lead.id for action in actions[:FREE_PREVIEW_ACTIONS]]
