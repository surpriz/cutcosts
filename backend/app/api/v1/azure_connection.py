"""Azure connection without a customer secret (V1-10).

Flow, timed in the audit trail from ``consent_requested`` to ``connected``:
1. ``POST /accounts/azure/app`` with the subscription id. CutCosts creates a
   pending account with a fresh connection code and returns the Microsoft
   consent page.
2. Microsoft sends the customer back to the website, which calls
   ``POST /accounts/azure/consent``. CutCosts finds its own application in the
   customer tenant and returns the link that deploys the read-only role.
3. ``POST /accounts/{id}/azure/verify``. CutCosts reads the role assignment and
   its code, and marks the account connected.

No customer secret is stored at any step. The tenant sent back by the browser
proves nothing: only the code read on the subscription connects the account.
"""

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from jose import jwt  # type: ignore[import-untyped]
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_real_org
from app.core.config import settings
from app.core.database import get_db
from app.core.rate_limit import api_default_limit, rate_limit_by_ip
from app.core.security import decode_token
from app.core.subscription_dependencies import check_cloud_account_limit
from app.core.tenancy import get_owned_or_404, scoped
from app.domain.enums import ConnectionMethod, ConnectionStatus
from app.models.cloud_account import CloudAccount as CloudAccountModel
from app.models.organization import Organization
from app.models.user import User
from app.providers.azure_session import (
    PORTAL_URL,
    AzureAccessRefusedError,
    AzureConnectionError,
    azure_target_for,
    consent_url,
    deploy_url,
    filled_template,
    is_configured,
    principal_in_tenant,
    tenant_of_subscription,
    verify_access,
)
from app.schemas.cloud_account import AzureConnectionStart, CloudAccount
from app.services import audit
from app.services.organizations import get_default_client

router = APIRouter()
template_router = APIRouter()

CONNECTION_CODE_BYTES = 32
CONSENT_TOKEN = "azure_consent"
TEMPLATE_TOKEN = "azure_template"
CONSENT_LIFETIME = timedelta(minutes=30)
TEMPLATE_LIFETIME = timedelta(hours=1)


class AzureConnectionRequest(BaseModel):
    """Start an Azure connection. No secret is ever asked for."""

    subscription_id: uuid.UUID
    account_name: str = Field(..., min_length=1, max_length=255)
    regions: list[str] | None = Field(default=None, max_length=30)
    description: str | None = Field(default=None, max_length=1000)


class AzureConsentRequest(BaseModel):
    """What Microsoft sent back to the website."""

    tenant: uuid.UUID
    state: str = Field(..., min_length=1, max_length=2048)


def _check_open() -> None:
    if "azure" not in settings.enabled_providers:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "New Azure connections are not available")
    if not is_configured():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The Azure connection is not configured"
        )


def _sign(kind: str, lifetime: timedelta, **claims: str) -> str:
    payload: dict[str, Any] = {
        **claims,
        "type": kind,
        "exp": datetime.now(timezone.utc) + lifetime,
    }
    token: str = jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token


def _read(kind: str, token: str) -> dict[str, Any] | None:
    payload = decode_token(token)
    return payload if payload and payload.get("type") == kind else None


def _next_step(account: CloudAccountModel, user: User) -> AzureConnectionStart:
    state = _sign(CONSENT_TOKEN, CONSENT_LIFETIME, sub=str(user.id), account=str(account.id))
    link = None
    if account.azure_principal_id:
        link = deploy_url(_sign(TEMPLATE_TOKEN, TEMPLATE_LIFETIME, account=str(account.id)))
    assert account.azure_tenant_id is not None
    return AzureConnectionStart(
        account=CloudAccount.model_validate(account),
        consent_url=consent_url(account.azure_tenant_id, state),
        deploy_url=link,
    )


async def _find_tenant(subscription_id: str) -> str:
    try:
        return await tenant_of_subscription(subscription_id)
    except AzureAccessRefusedError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"{exc}. Copy the Subscription ID, not the Tenant ID (or Directory ID).",
        ) from exc
    except AzureConnectionError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"{exc}. Try again.") from exc


def _is_legacy(account: CloudAccountModel) -> bool:
    return account.connection_method == ConnectionMethod.LEGACY_KEYS.value


def _is_pending(account: CloudAccountModel) -> bool:
    """Whether the connection by consent still has steps to go.

    True for an account that still uses a stored secret: it keeps scanning with
    it until the new role is verified.
    """
    return _is_legacy(account) or (
        account.connection_method == ConnectionMethod.APP_CONSENT.value
        and account.connection_status != ConnectionStatus.CONNECTED.value
    )


@router.post(
    "/azure/app",
    response_model=AzureConnectionStart,
    status_code=status.HTTP_201_CREATED,
    summary="Start an Azure connection",
)
@api_default_limit
async def start_azure_connection(
    request: Request,
    response: Response,
    body: AzureConnectionRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    organization: Annotated[Organization, Depends(get_real_org)],
    current_user: Annotated[User, Depends(get_current_active_user)],
) -> AzureConnectionStart:
    """Create a pending Azure account and the code its role must carry.

    Calling it again for an account still pending keeps the same code, so a role
    already deployed keeps working. An account that still uses a stored secret
    starts its reconnection here and keeps its history. A connected account is
    refused.
    """
    _check_open()
    subscription_id = str(body.subscription_id)
    existing = (
        await db.execute(
            scoped(select(CloudAccountModel), CloudAccountModel, organization.id).where(
                CloudAccountModel.provider == "azure",
                # Accounts connected by secret kept the case the user typed.
                func.lower(CloudAccountModel.account_identifier) == subscription_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        if not _is_pending(existing):
            raise HTTPException(status.HTTP_409_CONFLICT, "This subscription is already connected")
        tenant_id = await _find_tenant(subscription_id)
        if existing.azure_tenant_id != tenant_id:
            # Never asked before, or the subscription moved to another tenant.
            existing.azure_tenant_id = tenant_id
            existing.azure_principal_id = None
        if existing.external_id is None:
            existing.external_id = secrets.token_urlsafe(CONNECTION_CODE_BYTES)
            await audit.record(
                db,
                organization_id=organization.id,
                actor=str(current_user.id),
                action=audit.ACCOUNT_CONSENT_REQUESTED,
                target=str(existing.id),
                details={
                    "provider": "azure",
                    "subscription_id": subscription_id,
                    "reconnection": True,
                },
            )
        await db.commit()
        await db.refresh(existing)
        return _next_step(existing, current_user)

    # Only a new account counts against the plan.
    await check_cloud_account_limit(current_user, db)

    tenant_id = await _find_tenant(subscription_id)
    default_client = await get_default_client(db, organization.id)
    account = CloudAccountModel(
        user_id=current_user.id,
        organization_id=organization.id,
        client_id=default_client.id if default_client else None,
        provider="azure",
        account_name=body.account_name,
        account_identifier=subscription_id,
        connection_method=ConnectionMethod.APP_CONSENT.value,
        connection_status=ConnectionStatus.PENDING.value,
        external_id=secrets.token_urlsafe(CONNECTION_CODE_BYTES),
        azure_tenant_id=tenant_id,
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
        action=audit.ACCOUNT_CONSENT_REQUESTED,
        target=str(account.id),
        details={"provider": "azure", "subscription_id": subscription_id},
    )
    await db.commit()
    await db.refresh(account)
    return _next_step(account, current_user)


@router.post(
    "/azure/consent",
    response_model=AzureConnectionStart,
    summary="Record the consent given on the Microsoft page",
)
@api_default_limit
async def receive_azure_consent(
    request: Request,
    response: Response,
    body: AzureConsentRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    organization: Annotated[Organization, Depends(get_real_org)],
) -> AzureConnectionStart:
    """Find CutCosts' application in the tenant, then give the role to deploy."""
    _check_open()
    state = _read(CONSENT_TOKEN, body.state)
    if state is None or state.get("sub") != str(current_user.id):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "This link has expired. Start the connection again."
        )
    account = await get_owned_or_404(
        db, CloudAccountModel, uuid.UUID(str(state["account"])), organization.id
    )
    if not _is_pending(account):
        raise HTTPException(status.HTTP_409_CONFLICT, "This subscription is already connected")

    tenant_id = str(body.tenant)
    if tenant_id != account.azure_tenant_id:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "The consent was given in another tenant than the one of this subscription.",
        )
    try:
        principal_id = await principal_in_tenant(tenant_id)
    except AzureConnectionError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"CutCosts is not available in your tenant yet: {exc}. Try again in a minute.",
        ) from exc

    account.azure_principal_id = principal_id
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(current_user.id),
        action=audit.ACCOUNT_CONSENT_RECEIVED,
        target=str(account.id),
        details={"provider": "azure", "tenant_id": tenant_id},
    )
    await db.commit()
    await db.refresh(account)
    return _next_step(account, current_user)


@router.post(
    "/{account_id}/azure/verify",
    response_model=CloudAccount,
    summary="Verify the Azure role and connect the account",
)
@api_default_limit
async def verify_azure_connection(
    request: Request,
    response: Response,
    account_id: uuid.UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_active_user)],
    organization: Annotated[Organization, Depends(get_real_org)],
) -> CloudAccountModel:
    """Read the role and its code once. On success the account is scannable."""
    _check_open()
    account = await get_owned_or_404(db, CloudAccountModel, account_id, organization.id)
    reconnecting = _is_legacy(account)
    if account.provider != "azure" or not (
        reconnecting or account.connection_method == ConnectionMethod.APP_CONSENT.value
    ):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This account does not use this method")

    try:
        await verify_access(azure_target_for(account))
    except AzureConnectionError as exc:
        # The stored secret still works: a failed reconnection breaks nothing.
        if not reconnecting:
            account.connection_status = ConnectionStatus.ERROR.value
            account.scheduled_scan_enabled = False
        await audit.record(
            db,
            organization_id=organization.id,
            actor=str(current_user.id),
            action=audit.ACCOUNT_VERIFICATION_FAILED,
            target=str(account.id),
            details={"provider": "azure", "reason": str(exc)},
        )
        await db.commit()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"{exc}.") from exc

    account.connection_status = ConnectionStatus.CONNECTED.value
    if reconnecting:
        # One transaction: the account never has two connections, nor none.
        account.connection_method = ConnectionMethod.APP_CONSENT.value
        account.credentials_encrypted = None
        await audit.record(
            db,
            organization_id=organization.id,
            actor=str(current_user.id),
            action=audit.ACCOUNT_SECRET_REMOVED,
            target=str(account.id),
            details={"provider": "azure"},
        )
    else:
        account.scheduled_scan_enabled = True
    details: dict[str, Any] = {
        "provider": "azure",
        "connection_method": ConnectionMethod.APP_CONSENT.value,
    }
    if not reconnecting:  # a reconnected account was created long before
        started = account.created_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=timezone.utc)
        details["seconds_since_start"] = int((datetime.now(timezone.utc) - started).total_seconds())
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(current_user.id),
        action=audit.ACCOUNT_CONNECTED,
        target=str(account.id),
        details=details,
    )
    await db.commit()
    await db.refresh(account)
    return account


@template_router.get(
    "/role-template/{token}.json",
    summary="Role template of one pending Azure account",
    response_class=JSONResponse,
)
@rate_limit_by_ip("30/minute")
async def azure_role_template(
    request: Request,
    response: Response,
    token: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> JSONResponse:
    """Public on purpose: the Azure portal reads it from the customer's browser.

    The address is signed and expires. It holds identifiers, never a secret.
    """
    payload = _read(TEMPLATE_TOKEN, token) if "azure" in settings.enabled_providers else None
    account = None
    if payload is not None:
        account = await db.get(CloudAccountModel, uuid.UUID(str(payload["account"])))
    if account is None or not account.azure_principal_id or not account.external_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This link has expired")
    return JSONResponse(
        filled_template(account.azure_principal_id, account.external_id),
        headers={"Access-Control-Allow-Origin": PORTAL_URL, "Cache-Control": "no-store"},
    )
