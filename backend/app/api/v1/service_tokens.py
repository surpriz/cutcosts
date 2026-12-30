"""Tokens of third-party services (rule 7.3): list, add, replace, revoke.

Owners and admins only, never a demo organization. No route returns a token:
only its last four characters. Slack and Teams are not handled here: they are
connected channel by channel, in ``chat_channels.py``.

Free / paid: adding and replacing are paid (403). Listing and revoking stay
open, so that a customer who stops paying can always take a token back.
"""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_current_org
from app.api.no_echo import NoEchoRoute
from app.core.config import settings
from app.core.database import get_db
from app.core.paywall_dependencies import get_paywall_context
from app.core.tenancy import get_owned_or_404
from app.domain.enums import CHAT_SERVICES, TokenService
from app.models.organization import Organization
from app.models.user import User
from app.models.vault import ServiceToken
from app.schemas.paywall import PaywallContext
from app.schemas.service_token import (
    ServiceTokenIn,
    ServiceTokenOut,
    ServiceTokensOut,
    TokenIn,
)
from app.services.organizations import EDITOR_ROLES, get_membership
from app.vault.crypto import VaultError
from app.vault.service import (
    AlreadyConnectedError,
    InvalidTokenError,
    TokenNotFoundError,
    add_token,
    list_tokens,
    replace_token,
    revoke_token,
)

logger = logging.getLogger(__name__)


router = APIRouter(route_class=NoEchoRoute)

DbSession = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_active_user)]
Paywall = Annotated[PaywallContext, Depends(get_paywall_context)]


async def get_vault_org(
    db: DbSession,
    organization: Annotated[Organization, Depends(get_current_org)],
    user: CurrentUser,
) -> Organization:
    """The current organization, for those who may manage its tokens."""
    if organization.is_demo:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This is a demo organization: it cannot hold a token.",
        )
    member = await get_membership(db, organization.id, user.id)
    if member is None or member.role not in EDITOR_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your role cannot manage the connected services.",
        )
    return organization


VaultOrg = Annotated[Organization, Depends(get_vault_org)]


def _require_paid(paywall: PaywallContext) -> None:
    if not paywall.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Connecting a service requires a paid plan.",
        )


def _is_open(service: TokenService) -> bool:
    return service.value in settings.enabled_token_services and service not in CHAT_SERVICES


async def _owned(db: AsyncSession, token_id: uuid.UUID, organization: Organization) -> None:
    """404 for a missing token, one of another organization, or one of a chat channel."""
    token = await get_owned_or_404(db, ServiceToken, token_id, organization.id)
    if TokenService(token.service) in CHAT_SERVICES:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not found")


def _refusal(exc: VaultError) -> HTTPException:
    """``detail`` is a code: the interface has the words, in both languages."""
    if isinstance(exc, InvalidTokenError):
        return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail="invalid_token")
    if isinstance(exc, AlreadyConnectedError):
        return HTTPException(status.HTTP_409_CONFLICT, detail="already_connected")
    if isinstance(exc, TokenNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, detail="Not found")
    logger.error("Token vault: %s", exc)
    return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="vault_unavailable")


@router.get("", response_model=ServiceTokensOut)
async def get_service_tokens(
    db: DbSession, organization: VaultOrg, paywall: Paywall
) -> ServiceTokensOut:
    tokens = await list_tokens(db, organization.id)
    return ServiceTokensOut(
        can_write=paywall.can_view_details,
        services=[s for s in TokenService if _is_open(s)],
        tokens=[
            ServiceTokenOut.model_validate(token)
            for token in tokens
            if TokenService(token.service) not in CHAT_SERVICES
        ],
    )


@router.post("", response_model=ServiceTokenOut, status_code=status.HTTP_201_CREATED)
async def create_service_token(
    payload: ServiceTokenIn,
    db: DbSession,
    organization: VaultOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> ServiceTokenOut:
    _require_paid(paywall)
    if not _is_open(payload.service):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="service_closed")
    try:
        row = await add_token(db, organization.id, payload.service, payload.token, user_id=user.id)
    except VaultError as exc:
        await db.rollback()
        raise _refusal(exc) from None
    await db.commit()
    return ServiceTokenOut.model_validate(row)


@router.put("/{token_id}", response_model=ServiceTokenOut)
async def replace_service_token(
    token_id: uuid.UUID,
    payload: TokenIn,
    db: DbSession,
    organization: VaultOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> ServiceTokenOut:
    await _owned(db, token_id, organization)
    _require_paid(paywall)
    try:
        row = await replace_token(db, organization.id, token_id, payload.token, user_id=user.id)
    except VaultError as exc:
        await db.rollback()
        raise _refusal(exc) from None
    await db.commit()
    return ServiceTokenOut.model_validate(row)


@router.delete("/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_service_token(
    token_id: uuid.UUID, db: DbSession, organization: VaultOrg, user: CurrentUser
) -> None:
    await _owned(db, token_id, organization)
    try:
        await revoke_token(db, organization.id, token_id, user_id=user.id)
    except VaultError as exc:
        await db.rollback()
        raise _refusal(exc) from None
    await db.commit()
