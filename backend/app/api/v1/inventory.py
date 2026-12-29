"""Inventory API endpoints (Cost Intelligence)."""

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession
from slowapi import Limiter

from app.api.deps import get_current_org, get_db
from app.core.config import settings
from app.core.paywall_dependencies import get_paywall_context
from app.core.rate_limit import get_user_identifier
from app.core.tenancy import get_owned_or_404
from app.crud import all_cloud_resource as crud_inventory
from app.models.all_cloud_resource import AllCloudResource as AllCloudResourceModel
from app.models.cloud_account import CloudAccount
from app.models.organization import Organization
from app.services.cloud_bills import latest_bill
from app.schemas.all_cloud_resource import (
    AllCloudResource,
    CostBreakdown,
    HighCostResource,
    InventoryStats,
    OptimizationRecommendation,
)
from app.schemas.paywall import PaywallContext
from app.models.all_cloud_resource import OptimizationPriority

router = APIRouter()
limiter = Limiter(key_func=get_user_identifier)


@router.get("/stats", response_model=InventoryStats)
@limiter.limit(settings.RATE_LIMIT_API_DEFAULT)
async def get_inventory_stats(
    request: Request,
    cloud_account_id: uuid.UUID = Query(..., description="Cloud account ID"),
    organization: Organization = Depends(get_current_org),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """
    Get inventory statistics for a cloud account.

    Returns comprehensive statistics including:
    - Total resources and costs
    - Breakdown by type, region, provider
    - Optimization opportunities
    - High-cost resources count
    """
    account = await get_owned_or_404(
        db, CloudAccount, cloud_account_id, organization.id, detail="Cloud account not found"
    )

    stats = await crud_inventory.get_inventory_stats(db, cloud_account_id)

    # Add by_provider (derived from account)
    stats["by_provider"] = {account.provider: stats["total_resources"]}
    stats["inventory_pending"] = await crud_inventory.is_inventory_pending(db, cloud_account_id)
    bill = await latest_bill(db, organization.id, cloud_account_id)
    if bill is not None:
        stats["last_bill"] = {
            "month": bill.month,
            "amount": bill.amount,
            "currency": bill.currency,
        }

    return stats


@router.get("/cost-breakdown", response_model=CostBreakdown)
@limiter.limit(settings.RATE_LIMIT_API_DEFAULT)
async def get_cost_breakdown(
    request: Request,
    cloud_account_id: uuid.UUID = Query(..., description="Cloud account ID"),
    organization: Organization = Depends(get_current_org),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """
    Get detailed cost breakdown by type, region, and provider.

    Useful for identifying where cloud spend is concentrated.
    """
    account = await get_owned_or_404(
        db, CloudAccount, cloud_account_id, organization.id, detail="Cloud account not found"
    )

    breakdown = await crud_inventory.get_cost_breakdown(db, cloud_account_id)

    # Add provider breakdown
    stats = await crud_inventory.get_inventory_stats(db, cloud_account_id)
    breakdown["by_provider"] = [
        {
            "provider": account.provider,
            "count": stats["total_resources"],
            "total_monthly_cost": stats["total_monthly_cost"],
        }
    ]

    return breakdown


@router.get("/high-cost-resources", response_model=list[HighCostResource])
@limiter.limit(settings.RATE_LIMIT_API_DEFAULT)
async def get_high_cost_resources(
    request: Request,
    cloud_account_id: uuid.UUID = Query(..., description="Cloud account ID"),
    min_cost: float = Query(100.0, description="Minimum monthly cost threshold"),
    limit: int = Query(10, ge=1, le=100, description="Maximum number of results"),
    organization: Organization = Depends(get_current_org),
    db: AsyncSession = Depends(get_db),
    paywall_ctx: PaywallContext = Depends(get_paywall_context),
) -> list[AllCloudResource]:
    """
    Get high-cost resources above specified threshold.

    By default, returns resources costing >$100/month.
    Requires a paid plan.
    """
    if not paywall_ctx.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="High-cost resource details require a paid plan.",
        )
    await get_owned_or_404(
        db, CloudAccount, cloud_account_id, organization.id, detail="Cloud account not found"
    )

    resources = await crud_inventory.get_high_cost_resources(
        db, cloud_account_id, min_cost, limit
    )
    return resources


@router.get("/optimizable-resources", response_model=list[AllCloudResource])
@limiter.limit(settings.RATE_LIMIT_API_DEFAULT)
async def get_optimizable_resources(
    request: Request,
    cloud_account_id: uuid.UUID = Query(..., description="Cloud account ID"),
    priority: OptimizationPriority | None = Query(
        None, description="Filter by optimization priority"
    ),
    min_savings: float | None = Query(
        None, description="Minimum monthly savings threshold"
    ),
    limit: int = Query(100, ge=1, le=500, description="Maximum number of results"),
    organization: Organization = Depends(get_current_org),
    db: AsyncSession = Depends(get_db),
    paywall_ctx: PaywallContext = Depends(get_paywall_context),
) -> list[AllCloudResource]:
    """
    Get resources with optimization opportunities.

    Returns resources that can be optimized to reduce costs.
    Requires a paid plan.
    """
    if not paywall_ctx.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Optimization details require a paid plan.",
        )
    await get_owned_or_404(
        db, CloudAccount, cloud_account_id, organization.id, detail="Cloud account not found"
    )

    resources = await crud_inventory.get_optimizable_resources(
        db, cloud_account_id, priority, min_savings, limit
    )
    return resources


@router.get("/resources", response_model=list[AllCloudResource])
@limiter.limit(settings.RATE_LIMIT_API_DEFAULT)
async def get_all_resources(
    request: Request,
    cloud_account_id: uuid.UUID = Query(..., description="Cloud account ID"),
    resource_type: str | None = Query(None, description="Filter by resource type"),
    is_optimizable: bool | None = Query(
        None, description="Filter by optimization status"
    ),
    min_cost: float | None = Query(None, description="Minimum monthly cost filter"),
    skip: int = Query(0, ge=0, description="Number of records to skip"),
    limit: int = Query(100, ge=1, le=500, description="Maximum number of results"),
    organization: Organization = Depends(get_current_org),
    db: AsyncSession = Depends(get_db),
    paywall_ctx: PaywallContext = Depends(get_paywall_context),
) -> list[AllCloudResource]:
    """
    Get all cloud resources for an account (with filters).

    Returns paginated list of all resources from the latest scan.
    Requires a paid plan.
    """
    if not paywall_ctx.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Resource details require a paid plan.",
        )
    await get_owned_or_404(
        db, CloudAccount, cloud_account_id, organization.id, detail="Cloud account not found"
    )

    resources = await crud_inventory.get_resources_by_account(
        db, cloud_account_id, resource_type, is_optimizable, min_cost, skip, limit
    )
    return resources


@router.get("/resources/{resource_id}", response_model=AllCloudResource)
@limiter.limit(settings.RATE_LIMIT_API_DEFAULT)
async def get_resource_details(
    request: Request,
    resource_id: uuid.UUID,
    organization: Organization = Depends(get_current_org),
    db: AsyncSession = Depends(get_db),
    paywall_ctx: PaywallContext = Depends(get_paywall_context),
) -> AllCloudResource:
    """
    Get detailed information for a specific resource.

    Requires a paid plan.
    """
    if not paywall_ctx.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail="Resource details require a paid plan.",
        )
    return await get_owned_or_404(
        db, AllCloudResourceModel, resource_id, organization.id, detail="Resource not found"
    )
