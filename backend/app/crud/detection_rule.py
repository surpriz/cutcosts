"""CRUD operations for detection rules.

Rules belong to an organization: its members share them, and a scan applies
the rules of the scanned account's organization.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import scoped
from app.models.detection_rule import DEFAULT_DETECTION_RULES, DetectionRule


async def get_organization_rules(
    db: AsyncSession, organization_id: uuid.UUID
) -> list[DetectionRule]:
    """
    Get the organization's custom detection rules.

    Empty when the organization keeps the defaults.
    """
    result = await db.execute(scoped(select(DetectionRule), DetectionRule, organization_id))
    return list(result.scalars().all())


async def get_rule_by_type(
    db: AsyncSession, organization_id: uuid.UUID, resource_type: str
) -> DetectionRule | None:
    """The organization's custom rule for a resource type, or None."""
    result = await db.execute(
        scoped(select(DetectionRule), DetectionRule, organization_id).where(
            DetectionRule.resource_type == resource_type
        )
    )
    return result.scalar_one_or_none()


async def get_effective_rules(
    db: AsyncSession, organization_id: uuid.UUID, resource_type: str
) -> dict:
    """
    Get effective detection rules for a resource type.

    Returns the organization's custom rules if they exist, otherwise the defaults.
    """
    custom_rule = await get_rule_by_type(db, organization_id, resource_type)
    if custom_rule:
        return custom_rule.rules
    return DEFAULT_DETECTION_RULES.get(resource_type, {})


async def create_or_update_rule(
    db: AsyncSession,
    organization_id: uuid.UUID,
    user_id: uuid.UUID,
    resource_type: str,
    rules: dict,
) -> DetectionRule:
    """
    Create or update the organization's rule for a resource type.

    Args:
        db: Database session
        organization_id: Organization that owns the rule
        user_id: Member who saves it
        resource_type: Resource type
        rules: Detection rules dictionary

    Returns:
        Created or updated detection rule object
    """
    rule = await get_rule_by_type(db, organization_id, resource_type)
    if rule:
        rule.rules = rules
        rule.user_id = user_id
    else:
        rule = DetectionRule(
            organization_id=organization_id,
            user_id=user_id,
            resource_type=resource_type,
            rules=rules,
        )
        db.add(rule)

    await db.flush()
    await db.refresh(rule)
    await db.commit()
    return rule


async def reset_to_defaults(
    db: AsyncSession, organization_id: uuid.UUID, resource_type: str | None = None
) -> int:
    """
    Reset the organization's detection rules to defaults.

    Args:
        db: Database session
        organization_id: Organization whose rules are reset
        resource_type: Optional resource type (if None, resets all)

    Returns:
        Number of rules deleted
    """
    statement = scoped(select(DetectionRule), DetectionRule, organization_id)
    if resource_type:
        statement = statement.where(DetectionRule.resource_type == resource_type)

    result = await db.execute(statement)
    rules = result.scalars().all()
    for rule in rules:
        await db.delete(rule)
    await db.commit()
    return len(rules)
