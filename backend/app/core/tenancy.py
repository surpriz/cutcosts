"""Tenant isolation helpers.

Rule: every query on customer data is filtered by ``organization_id``, and the
organization is never optional. Use these helpers instead of filtering by hand
in each route, and add an isolation test for every new endpoint.
"""

import uuid
from typing import Any, TypeVar

from fastapi import HTTPException, status
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession

ModelT = TypeVar("ModelT")


class TenantScopeError(RuntimeError):
    """Raised when code tries to query tenant data without a valid tenant."""


def _tenant_filter(model: type[Any], organization_id: uuid.UUID) -> Any:
    """The WHERE clause that keeps only the organization's rows of ``model``.

    Models carry their tenant directly (``organization_id``) or through the
    cloud account they belong to (``cloud_account_id``: scans, resources).
    """
    column = getattr(model, "organization_id", None)
    if column is not None:
        return column == organization_id

    account_column = getattr(model, "cloud_account_id", None)
    if account_column is not None:
        # Imported here: the models import the database module, not this one.
        from app.models.cloud_account import CloudAccount

        return account_column.in_(
            select(CloudAccount.id).where(CloudAccount.organization_id == organization_id)
        )

    raise TenantScopeError(f"{model.__name__} has no organization_id or cloud_account_id column")


def _require(organization_id: uuid.UUID | None) -> uuid.UUID:
    if not isinstance(organization_id, uuid.UUID):
        raise TenantScopeError("organization_id is required to query tenant data")
    return organization_id


def scoped(statement: Select[Any], model: type[Any], organization_id: uuid.UUID) -> Select[Any]:
    """Restrict ``statement`` to the rows of ``model`` owned by the organization."""
    return statement.where(_tenant_filter(model, _require(organization_id)))


async def get_owned(
    db: AsyncSession,
    model: type[ModelT],
    object_id: Any,
    organization_id: uuid.UUID,
) -> ModelT | None:
    """Fetch one row by primary key, only if it belongs to the organization."""
    primary_key = getattr(model, "id")  # noqa: B009 - generic model type
    statement = scoped(select(model).where(primary_key == object_id), model, organization_id)
    result = await db.execute(statement)
    found: ModelT | None = result.scalar_one_or_none()
    return found


async def get_owned_or_404(
    db: AsyncSession,
    model: type[ModelT],
    object_id: Any,
    organization_id: uuid.UUID,
    detail: str = "Not found",
) -> ModelT:
    """Like ``get_owned`` but answers 404, whether the row is missing or foreign.

    The same answer in both cases, so one tenant cannot probe another's ids.
    """
    found = await get_owned(db, model, object_id, organization_id)
    if found is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return found
