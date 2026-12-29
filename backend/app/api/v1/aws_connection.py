"""AWS connection by role (V0-04).

Flow, timed in the audit trail from ``role_issued`` to ``connected``:
1. ``POST /accounts/aws/role`` with the 12-digit AWS account id. CutCosts
   creates a pending account and a fresh ExternalId, and returns the
   one-click CloudFormation link.
2. The customer launches the stack, which creates a read-only role trusting
   CutCosts with that ExternalId.
3. ``POST /accounts/{id}/aws/role/verify``. CutCosts assumes the role, checks
   it lands in the declared account, and marks the account connected.

No customer secret is stored at any step.
"""

import secrets
import uuid
from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_real_org
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import api_default_limit
from app.core.subscription_dependencies import check_cloud_account_limit
from app.core.tenancy import get_owned_or_404, scoped
from app.domain.enums import ConnectionMethod, ConnectionStatus
from app.models.cloud_account import CloudAccount as CloudAccountModel
from app.models.organization import Organization
from app.models.user import User
from app.providers.aws_session import (
    AWSRoleError,
    RoleTarget,
    parse_role_arn,
    quick_create_url,
    stack_console_url,
    verify_role,
)
from app.schemas.cloud_account import (
    AWSRoleConnectionStart,
    AWSRoleConnectionVerify,
    AWSRoleUpdate,
    CloudAccount,
)
from app.services import audit
from app.services.organizations import get_default_client

router = APIRouter()

EXTERNAL_ID_BYTES = 32  # 43 url-safe characters, fits the 64-char column and template


class AWSRoleInitRequest(BaseModel):
    """Start an AWS connection by role. No key is ever asked for."""

    aws_account_id: str = Field(..., pattern=r"^\d{12}$")
    account_name: str = Field(..., min_length=1, max_length=255)
    regions: list[str] | None = Field(default=None, max_length=30)
    description: str | None = Field(default=None, max_length=1000)


def _new_external_id() -> str:
    return secrets.token_urlsafe(EXTERNAL_ID_BYTES)


def _role_arn(aws_account_id: str) -> str:
    return f"arn:aws:iam::{aws_account_id}:role/{settings.AWS_ROLE_DEFAULT_NAME}"


def _start_response(account: CloudAccountModel) -> AWSRoleConnectionStart:
    assert account.external_id is not None
    return AWSRoleConnectionStart(
        account=CloudAccount.model_validate(account),
        external_id=account.external_id,
        launch_url=quick_create_url(account.external_id),
        template_url=settings.AWS_ROLE_TEMPLATE_URL or None,
        cutcosts_principal_arn=settings.CUTCOSTS_AWS_PRINCIPAL_ARN or None,
        role_name=settings.AWS_ROLE_DEFAULT_NAME,
    )


@router.post(
    "/aws/role",
    response_model=AWSRoleConnectionStart,
    status_code=status.HTTP_201_CREATED,
    summary="Start an AWS connection by role",
)
@api_default_limit
async def start_aws_role_connection(
    request: Request,
    response: Response,
    body: AWSRoleInitRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    organization: Annotated[Organization, Depends(get_real_org)],
    current_user: Annotated[User, Depends(check_cloud_account_limit)],
) -> AWSRoleConnectionStart:
    """Create a pending AWS account and the ExternalId its role must require.

    Calling it again for an account still pending returns the same ExternalId,
    so a stack already launched keeps working. A connected account is refused.
    """
    if "aws" not in settings.enabled_providers:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "New AWS connections are not available")

    existing = (
        await db.execute(
            scoped(select(CloudAccountModel), CloudAccountModel, organization.id).where(
                CloudAccountModel.provider == "aws",
                CloudAccountModel.account_identifier == body.aws_account_id,
            )
        )
    ).scalar_one_or_none()

    if existing is not None:
        if (
            existing.connection_method == ConnectionMethod.ROLE.value
            and existing.connection_status != ConnectionStatus.CONNECTED.value
        ):
            return _start_response(existing)
        raise HTTPException(status.HTTP_409_CONFLICT, "This AWS account is already connected")

    default_client = await get_default_client(db, organization.id)
    account = CloudAccountModel(
        user_id=current_user.id,
        organization_id=organization.id,
        client_id=default_client.id if default_client else None,
        provider="aws",
        account_name=body.account_name,
        account_identifier=body.aws_account_id,
        connection_method=ConnectionMethod.ROLE.value,
        connection_status=ConnectionStatus.PENDING.value,
        role_arn=_role_arn(body.aws_account_id),
        external_id=_new_external_id(),
        credentials_encrypted=None,
        regions=body.regions,
        description=body.description,
        is_active=True,
        # Nothing to scan until the role is verified.
        scheduled_scan_enabled=False,
    )
    db.add(account)
    await db.flush()
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(current_user.id),
        action=audit.ACCOUNT_ROLE_ISSUED,
        target=str(account.id),
        details={"provider": "aws", "aws_account_id": body.aws_account_id},
    )
    await db.commit()
    await db.refresh(account)
    return _start_response(account)


@router.post(
    "/{account_id}/aws/role/verify",
    response_model=CloudAccount,
    summary="Verify the AWS role and connect the account",
)
@api_default_limit
async def verify_aws_role_connection(
    request: Request,
    response: Response,
    account_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    organization: Annotated[Organization, Depends(get_real_org)],
    body: AWSRoleConnectionVerify | None = None,
) -> CloudAccountModel:
    """Assume the role once. On success the account is connected and scannable."""
    account = await get_owned_or_404(db, CloudAccountModel, account_id, organization.id)
    if account.provider != "aws" or account.connection_method != ConnectionMethod.ROLE.value:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This account is not connected by role")
    assert account.external_id is not None

    role_arn = body.role_arn.strip() if body else account.role_arn
    try:
        if not role_arn:
            raise AWSRoleError("No role ARN to verify")
        if parse_role_arn(role_arn) != account.account_identifier:
            raise AWSRoleError("The role belongs to another AWS account")
        await verify_role(
            RoleTarget(
                role_arn=role_arn,
                external_id=account.external_id,
                session_name=f"cutcosts-verify-{str(account.id)[:8]}",
            )
        )
    except AWSRoleError as exc:
        account.connection_status = ConnectionStatus.ERROR.value
        await audit.record(
            db,
            organization_id=organization.id,
            actor=str(current_user.id),
            action=audit.ACCOUNT_VERIFICATION_FAILED,
            target=str(account.id),
            details={"provider": "aws", "reason": str(exc)},
        )
        await db.commit()
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"CutCosts could not assume the role: {exc}. "
            "Check that the CloudFormation stack finished and try again.",
        ) from exc

    issued_at = account.created_at
    account.role_arn = role_arn
    account.connection_status = ConnectionStatus.CONNECTED.value
    account.scheduled_scan_enabled = True
    seconds = None
    if issued_at is not None:
        now = datetime.now(timezone.utc)
        started = issued_at if issued_at.tzinfo else issued_at.replace(tzinfo=timezone.utc)
        seconds = int((now - started).total_seconds())
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(current_user.id),
        action=audit.ACCOUNT_CONNECTED,
        target=str(account.id),
        details={
            "provider": "aws",
            "connection_method": ConnectionMethod.ROLE.value,
            "seconds_since_role_issued": seconds,
        },
    )
    await db.commit()
    await db.refresh(account)
    return account


@router.get(
    "/{account_id}/aws/role/update",
    response_model=AWSRoleUpdate,
    summary="How to update the role of a connected AWS account",
)
async def aws_role_update(
    account_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    organization: Annotated[Organization, Depends(get_real_org)],
) -> AWSRoleUpdate:
    """Where to update the stack, for an account whose role lacks a permission.

    A customer keeps the template they deployed until they update their stack.
    """
    account = await get_owned_or_404(db, CloudAccountModel, account_id, organization.id)
    if account.connection_method != ConnectionMethod.ROLE.value:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This account is not connected by role")
    if not settings.AWS_ROLE_TEMPLATE_URL:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The role template is not published")
    return AWSRoleUpdate(
        console_url=stack_console_url(),
        template_url=settings.AWS_ROLE_TEMPLATE_URL,
        stack_name=settings.AWS_ROLE_STACK_NAME,
    )
