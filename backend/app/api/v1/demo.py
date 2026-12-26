"""Public demo (V0-19): the priority actions of the demo organization.

Open to anyone, without an account. There is no token and no session: these
routes only read, and only from an organization flagged ``is_demo``. Nothing
here takes an id, so no other organization can be reached.

Free / paid: visitors see the paid view, because every figure is made up.
Requests are limited per IP address by nginx, like the rest of ``/api/``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.actions import build_action_page
from app.api.v1.findings import finding_rows, to_finding_out
from app.core.database import get_db
from app.domain.enums import FindingStatus
from app.models.finding import Finding
from app.models.organization import Organization
from app.schemas.action import ActionPage
from app.schemas.finding import FindingPage

router = APIRouter()

DbSession = Annotated[AsyncSession, Depends(get_db)]


async def get_demo_org(db: DbSession) -> Organization:
    """The demo organization, or 404 when none was seeded."""
    organization = (
        await db.execute(
            select(Organization)
            .where(Organization.is_demo.is_(True))
            .order_by(Organization.created_at.desc(), Organization.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if organization is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="The demo is not available."
        )
    return organization


DemoOrg = Annotated[Organization, Depends(get_demo_org)]


@router.get("/actions", response_model=ActionPage)
async def list_demo_actions(
    db: DbSession,
    organization: DemoOrg,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ActionPage:
    """Priority actions and health score of the demo organization."""
    return await build_action_page(db, organization, details=True, limit=limit, offset=offset)


@router.get("/findings", response_model=FindingPage)
async def list_demo_findings(
    db: DbSession,
    organization: DemoOrg,
    status_filter: Annotated[list[FindingStatus] | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FindingPage:
    """Findings of the demo organization, for the ignored and resolved tabs."""
    statement = finding_rows(organization.id)
    if status_filter:
        statement = statement.where(Finding.status.in_([s.value for s in status_filter]))
    total = (await db.execute(select(func.count()).select_from(statement.subquery()))).scalar_one()
    rows = (
        await db.execute(
            statement.order_by(Finding.priority_score.desc(), Finding.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return FindingPage(
        items=[to_finding_out(f, r, c, True) for f, r, c in rows],
        total=total,
        limit=limit,
        offset=offset,
        redacted=False,
    )
