"""Organization lifecycle: every user works inside an organization."""

import uuid

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.enums import MemberRole, OrganizationType
from app.models.organization import ManagedClient, Member, Organization
from app.models.user import User
from app.vault.service import erase_organization

DEFAULT_ORGANIZATION_NAME = "My organization"
DEFAULT_CLIENT_NAME = "Default"

# Viewers read, they never change anything.
EDITOR_ROLES = frozenset({MemberRole.OWNER.value, MemberRole.ADMIN.value})


async def get_organization_for_user(db: AsyncSession, user_id: uuid.UUID) -> Organization | None:
    """The organization a user works in (the oldest membership for now).

    Choosing between several organizations arrives with the MSP mode (V2-12).
    """
    result = await db.execute(
        select(Organization)
        .join(Member, Member.organization_id == Organization.id)
        .where(Member.user_id == user_id)
        .order_by(Member.created_at.asc(), Member.id.asc())
        .limit(1)
    )
    return result.scalar_one_or_none()


def demo_user_ids() -> Select[tuple[uuid.UUID]]:
    """Ids of the users of demo organizations, to leave out of real statistics."""
    return (
        select(Member.user_id)
        .join(Organization, Organization.id == Member.organization_id)
        .where(Organization.is_demo.is_(True))
    )


async def get_membership(
    db: AsyncSession, organization_id: uuid.UUID, user_id: uuid.UUID
) -> Member | None:
    result = await db.execute(
        select(Member).where(Member.organization_id == organization_id, Member.user_id == user_id)
    )
    return result.scalar_one_or_none()


async def get_default_client(db: AsyncSession, organization_id: uuid.UUID) -> ManagedClient | None:
    result = await db.execute(
        select(ManagedClient)
        .where(ManagedClient.organization_id == organization_id)
        .order_by(ManagedClient.is_default.desc(), ManagedClient.created_at.asc())
        .limit(1)
    )
    return result.scalar_one_or_none()


async def ensure_personal_organization(db: AsyncSession, user: User) -> Organization:
    """Return the user's organization, creating it with its owner and default client.

    Idempotent. Flushes but does not commit: the caller owns the transaction.
    """
    existing = await get_organization_for_user(db, user.id)
    if existing is not None:
        return existing

    organization = Organization(
        id=uuid.uuid4(),
        name=DEFAULT_ORGANIZATION_NAME,
        type=OrganizationType.DIRECT.value,
    )
    db.add(organization)
    # Insert the organization first: the rows below reference it, and without
    # an ORM relationship the unit of work does not order the inserts for us.
    await db.flush()
    db.add(
        Member(
            organization_id=organization.id,
            user_id=user.id,
            role=MemberRole.OWNER.value,
        )
    )
    db.add(
        ManagedClient(
            organization_id=organization.id,
            name=DEFAULT_CLIENT_NAME,
            is_default=True,
        )
    )
    await db.flush()
    return organization


async def organizations_owned_only_by(db: AsyncSession, user_id: uuid.UUID) -> list[Organization]:
    """The organizations whose only member is this user."""
    member_counts = (
        select(Member.organization_id, func.count(Member.id).label("members"))
        .group_by(Member.organization_id)
        .subquery()
    )
    result = await db.execute(
        select(Organization)
        .join(Member, Member.organization_id == Organization.id)
        .join(member_counts, member_counts.c.organization_id == Organization.id)
        .where(Member.user_id == user_id, member_counts.c.members == 1)
    )
    return list(result.scalars().all())


async def delete_organizations_owned_only_by(db: AsyncSession, user_id: uuid.UUID) -> int:
    """Delete the organizations whose only member is this user.

    Called before deleting a user so no tenant data outlives its last member.
    Returns the number of organizations deleted.
    """
    organizations = await organizations_owned_only_by(db, user_id)
    for organization in organizations:
        await erase_organization(db, organization.id)
        await db.delete(organization)
    await db.flush()
    return len(organizations)
