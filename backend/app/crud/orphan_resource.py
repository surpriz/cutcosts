"""CRUD operations for orphan resources.

Every read takes the organization: a resource is only ever returned to the
organization that owns its cloud account.
"""

import uuid
from typing import Any

from sqlalchemy import Select, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import get_owned, scoped
from app.models.orphan_resource import OrphanResource, ResourceStatus
from app.models.scan import Scan
from app.schemas.orphan_resource import OrphanResourceCreate, OrphanResourceUpdate


async def create_orphan_resource(
    db: AsyncSession, resource_in: OrphanResourceCreate
) -> OrphanResource:
    """
    Create a new orphan resource.

    Args:
        db: Database session
        resource_in: Orphan resource creation data

    Returns:
        Created orphan resource object
    """
    resource = OrphanResource(**resource_in.model_dump())
    db.add(resource)
    await db.commit()
    await db.refresh(resource)
    return resource


async def get_orphan_resource_by_id(
    db: AsyncSession, resource_id: uuid.UUID, organization_id: uuid.UUID
) -> OrphanResource | None:
    """The organization's orphan resource with this id, or None if missing or foreign."""
    return await get_owned(db, OrphanResource, resource_id, organization_id)


async def get_orphan_resources_by_scan(
    db: AsyncSession,
    scan_id: uuid.UUID,
    organization_id: uuid.UUID,
    skip: int = 0,
    limit: int = 100,
) -> list[OrphanResource]:
    """
    Get orphan resources for one of the organization's scans.

    Args:
        db: Database session
        scan_id: Scan UUID
        organization_id: Organization that must own the scan's account
        skip: Number of records to skip
        limit: Maximum number of records to return

    Returns:
        List of orphan resource objects
    """
    result = await db.execute(
        scoped(select(OrphanResource), OrphanResource, organization_id)
        .where(OrphanResource.scan_id == scan_id)
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


def _latest_orphan_scan_ids(organization_id: uuid.UUID) -> Select[Any]:
    """Ids of the latest completed orphan scan of each of the organization's accounts.

    Inventory scans are left out so they do not hide the orphan results.
    """
    latest_per_account = (
        scoped(
            select(Scan.cloud_account_id, func.max(Scan.created_at).label("max_created_at")),
            Scan,
            organization_id,
        )
        .where(Scan.status == "completed", Scan.scan_type != "inventory")
        .group_by(Scan.cloud_account_id)
        .subquery()
    )
    return select(Scan.id).join(
        latest_per_account,
        and_(
            Scan.cloud_account_id == latest_per_account.c.cloud_account_id,
            Scan.created_at == latest_per_account.c.max_created_at,
        ),
    )


def _latest_resources(organization_id: uuid.UUID) -> Select[Any]:
    """The organization's orphan resources found by the latest scan of each account."""
    return scoped(select(OrphanResource), OrphanResource, organization_id).where(
        OrphanResource.scan_id.in_(_latest_orphan_scan_ids(organization_id))
    )


async def get_orphan_resources_by_account(
    db: AsyncSession,
    cloud_account_id: uuid.UUID,
    organization_id: uuid.UUID,
    status: ResourceStatus | None = None,
    resource_type: str | None = None,
    skip: int = 0,
    limit: int = 100,
) -> list[OrphanResource]:
    """
    Get orphan resources of one of the organization's accounts, from its latest scan.

    Args:
        db: Database session
        cloud_account_id: Cloud account UUID
        organization_id: Organization that must own the account
        status: Optional status filter
        resource_type: Optional resource type filter
        skip: Number of records to skip
        limit: Maximum number of records to return

    Returns:
        List of orphan resource objects from the latest completed scan
    """
    query = _latest_resources(organization_id).where(
        OrphanResource.cloud_account_id == cloud_account_id
    )
    if status:
        query = query.where(OrphanResource.status == status.value)
    if resource_type:
        query = query.where(OrphanResource.resource_type == resource_type)

    result = await db.execute(query.offset(skip).limit(limit))
    return list(result.scalars().all())


async def get_orphan_resources_by_organization(
    db: AsyncSession,
    organization_id: uuid.UUID,
    status: ResourceStatus | None = None,
    resource_type: str | None = None,
    skip: int = 0,
    limit: int = 100,
) -> list[OrphanResource]:
    """Orphan resources of all the organization's accounts, from each one's latest scan."""
    query = _latest_resources(organization_id)
    if status:
        query = query.where(OrphanResource.status == status.value)
    if resource_type:
        query = query.where(OrphanResource.resource_type == resource_type)

    result = await db.execute(query.offset(skip).limit(limit))
    return list(result.scalars().all())


async def update_orphan_resource(
    db: AsyncSession,
    resource: OrphanResource,
    resource_update: OrphanResourceUpdate,
) -> OrphanResource:
    """
    Update an orphan resource already fetched for its organization.

    Args:
        db: Database session
        resource: Resource to update
        resource_update: Resource update data

    Returns:
        Updated orphan resource object
    """
    update_data = resource_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        if field == "status" and isinstance(value, ResourceStatus):
            setattr(resource, field, value.value)
        else:
            setattr(resource, field, value)

    await db.commit()
    await db.refresh(resource)
    return resource


async def delete_orphan_resource(db: AsyncSession, resource: OrphanResource) -> None:
    """Delete an orphan resource already fetched for its organization."""
    await db.delete(resource)
    await db.commit()


async def get_orphan_resource_statistics(
    db: AsyncSession,
    organization_id: uuid.UUID,
    cloud_account_id: uuid.UUID | None = None,
    status: ResourceStatus | None = None,
) -> dict[str, Any]:
    """
    Get the organization's orphan resource statistics from the latest scans.

    Args:
        db: Database session
        organization_id: Organization whose resources are counted
        cloud_account_id: Optional cloud account UUID to filter by
        status: Optional status filter

    Returns:
        Dictionary with orphan resource statistics
    """
    query = _latest_resources(organization_id)
    if cloud_account_id:
        query = query.where(OrphanResource.cloud_account_id == cloud_account_id)
    if status:
        query = query.where(OrphanResource.status == status.value)

    result = await db.execute(query)
    resources = result.scalars().all()

    by_type: dict[str, int] = {}
    cost_by_type: dict[str, float] = {}
    by_region: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for resource in resources:
        kind = resource.resource_type
        by_type[kind] = by_type.get(kind, 0) + 1
        cost_by_type[kind] = cost_by_type.get(kind, 0.0) + resource.estimated_monthly_cost
        by_region[resource.region] = by_region.get(resource.region, 0) + 1
        by_status[resource.status] = by_status.get(resource.status, 0) + 1

    total_monthly_cost = sum(resource.estimated_monthly_cost for resource in resources)
    total_annual_cost = total_monthly_cost * 12

    return {
        "total_resources": len(resources),
        "by_type": by_type,
        "cost_by_type": {kind: round(cost, 2) for kind, cost in cost_by_type.items()},
        "by_region": by_region,
        "by_status": by_status,
        "total_monthly_cost": round(total_monthly_cost, 2),
        "total_annual_cost": round(total_annual_cost, 2),
    }


async def get_top_cost_resources(
    db: AsyncSession,
    organization_id: uuid.UUID,
    cloud_account_id: uuid.UUID | None = None,
    limit: int = 10,
) -> list[OrphanResource]:
    """
    Get the organization's most expensive orphan resources from the latest scans.

    Args:
        db: Database session
        organization_id: Organization whose resources are listed
        cloud_account_id: Optional cloud account UUID to filter by
        limit: Maximum number of resources to return

    Returns:
        List of orphan resources sorted by cost (descending)
    """
    query = _latest_resources(organization_id).order_by(
        OrphanResource.estimated_monthly_cost.desc()
    )
    if cloud_account_id:
        query = query.where(OrphanResource.cloud_account_id == cloud_account_id)

    result = await db.execute(query.limit(limit))
    return list(result.scalars().all())
