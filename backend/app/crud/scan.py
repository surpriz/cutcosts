"""CRUD operations for scans."""

import uuid
from datetime import datetime

from sqlalchemy import ColumnElement, desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload

from app.core.tenancy import get_owned, scoped
from app.models.scan import Scan, ScanStatus
from app.schemas.scan import ScanCreate, ScanUpdate


async def create_scan(db: AsyncSession, scan_in: ScanCreate) -> Scan:
    """
    Create a new scan job.

    Args:
        db: Database session
        scan_in: Scan creation data

    Returns:
        Created scan object
    """
    scan = Scan(
        cloud_account_id=scan_in.cloud_account_id,
        scan_type=scan_in.scan_type.value,
        status=ScanStatus.PENDING.value,
    )
    db.add(scan)
    await db.commit()
    await db.refresh(scan)
    return scan


def _not_superseded() -> ColumnElement[bool]:
    """Keeps, for each account, its latest completed scan and anything newer.

    A newer scan still running or failed does not hide the last results. Orphan
    and inventory scans are followed separately.
    """
    newer = aliased(Scan)
    latest_completed = (
        select(func.max(newer.created_at))
        .where(
            newer.cloud_account_id == Scan.cloud_account_id,
            newer.status == ScanStatus.COMPLETED.value,
            (newer.scan_type == "inventory") == (Scan.scan_type == "inventory"),
        )
        .correlate(Scan)
        .scalar_subquery()
    )
    return or_(latest_completed.is_(None), Scan.created_at >= latest_completed)


async def is_history(db: AsyncSession, scan: Scan) -> bool:
    """Whether a more recent completed scan of the same account replaced this one."""
    result = await db.execute(select(Scan.id).where(Scan.id == scan.id, _not_superseded()))
    return result.first() is None


async def get_scan_by_id(
    db: AsyncSession,
    scan_id: uuid.UUID,
    organization_id: uuid.UUID,
    load_resources: bool = False,
) -> Scan | None:
    """
    Get one of the organization's scans by ID.

    Args:
        db: Database session
        scan_id: Scan UUID
        organization_id: Organization that must own the scan's account
        load_resources: Whether to eagerly load orphan resources

    Returns:
        Scan object, or None if missing or foreign
    """
    if not load_resources:
        return await get_owned(db, Scan, scan_id, organization_id)

    query = scoped(select(Scan).where(Scan.id == scan_id), Scan, organization_id)

    if load_resources:
        query = query.options(selectinload(Scan.orphan_resources))

    result = await db.execute(query)
    return result.scalar_one_or_none()


async def get_scans_by_account(
    db: AsyncSession,
    cloud_account_id: uuid.UUID,
    organization_id: uuid.UUID,
    skip: int = 0,
    limit: int = 100,
    *,
    history: bool = True,
) -> list[Scan]:
    """
    Get orphan scans for one of the organization's cloud accounts.

    Excludes inventory scans (cost intelligence) to avoid confusion.

    Args:
        db: Database session
        cloud_account_id: Cloud account UUID
        organization_id: Organization that must own the account
        skip: Number of records to skip
        limit: Maximum number of records to return
        history: False leaves out the scans a more recent one replaced

    Returns:
        List of orphan scan objects
    """
    query = scoped(select(Scan), Scan, organization_id).where(
        Scan.cloud_account_id == cloud_account_id,
        Scan.scan_type != "inventory",
    )
    if not history:
        query = query.where(_not_superseded())
    result = await db.execute(
        query.order_by(desc(Scan.created_at))
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def get_scans_by_organization(
    db: AsyncSession,
    organization_id: uuid.UUID,
    skip: int = 0,
    limit: int = 100,
    *,
    history: bool = True,
) -> list[Scan]:
    """
    Get the orphan scans of all the organization's cloud accounts.

    Excludes inventory scans (cost intelligence) to avoid confusion. Without
    ``history``, leaves out the scans a more recent one replaced.
    """
    query = scoped(select(Scan), Scan, organization_id).where(Scan.scan_type != "inventory")
    if not history:
        query = query.where(_not_superseded())
    result = await db.execute(
        query.order_by(desc(Scan.created_at))
        .offset(skip)
        .limit(limit)
    )
    return list(result.scalars().all())


async def update_scan(
    db: AsyncSession, scan_id: uuid.UUID, scan_update: ScanUpdate
) -> Scan | None:
    """
    Update a scan.

    Args:
        db: Database session
        scan_id: Scan UUID
        scan_update: Scan update data

    Returns:
        Updated scan object or None if not found
    """
    result = await db.execute(select(Scan).where(Scan.id == scan_id))
    scan = result.scalar_one_or_none()

    if not scan:
        return None

    update_data = scan_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(scan, field, value)

    await db.commit()
    await db.refresh(scan)
    return scan


async def get_scan_statistics(
    db: AsyncSession,
    organization_id: uuid.UUID,
    cloud_account_id: uuid.UUID | None = None,
) -> dict[str, int | float]:
    """
    Get the organization's scan statistics.

    Args:
        db: Database session
        organization_id: Organization whose scans are counted
        cloud_account_id: Optional cloud account UUID to filter by

    Returns:
        Dictionary with scan statistics
    """
    # Filter out INVENTORY scans from statistics (only count orphan scans)
    query = scoped(select(Scan), Scan, organization_id).where(Scan.scan_type != "inventory")

    if cloud_account_id:
        query = query.where(Scan.cloud_account_id == cloud_account_id)

    result = await db.execute(query)
    scans = result.scalars().all()

    completed_scans = [s for s in scans if s.status == ScanStatus.COMPLETED.value]
    failed_scans = [s for s in scans if s.status == ScanStatus.FAILED.value]

    # Only count latest scan per account to avoid duplicate counting
    # when users run multiple scans on the same account
    latest_scans_by_account: dict[uuid.UUID, Scan] = {}
    for scan in completed_scans:
        account_id = scan.cloud_account_id
        if account_id not in latest_scans_by_account:
            latest_scans_by_account[account_id] = scan
        else:
            # Keep the most recent scan based on created_at
            if scan.created_at > latest_scans_by_account[account_id].created_at:
                latest_scans_by_account[account_id] = scan

    latest_scans = list(latest_scans_by_account.values())

    total_orphan_resources = sum(s.orphan_resources_found for s in latest_scans)
    total_monthly_waste = sum(s.estimated_monthly_waste for s in latest_scans)

    last_scan = None
    if completed_scans:
        last_scan = max(
            (s.completed_at for s in completed_scans if s.completed_at), default=None
        )

    return {
        "total_scans": len(scans),
        "completed_scans": len(completed_scans),
        "failed_scans": len(failed_scans),
        "total_orphan_resources": total_orphan_resources,
        "total_monthly_waste": round(total_monthly_waste, 2),
        "last_scan_at": last_scan,
    }


async def delete_scan(db: AsyncSession, scan: Scan) -> None:
    """Delete a scan already fetched for its organization, with its orphan resources."""
    await db.delete(scan)
    await db.commit()


async def delete_all_scans_by_organization(db: AsyncSession, organization_id: uuid.UUID) -> int:
    """
    Delete all scans of the organization's cloud accounts.

    Returns:
        Number of scans deleted
    """
    result = await db.execute(scoped(select(Scan), Scan, organization_id))
    scans = result.scalars().all()

    # Delete all scans
    for scan in scans:
        await db.delete(scan)

    await db.commit()
    return len(scans)
