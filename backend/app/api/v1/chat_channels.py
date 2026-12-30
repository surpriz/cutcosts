"""Slack and Teams channels that receive alerts (V1-04).

Owners and admins only, never a demo organization. No route returns a webhook
address or a token.

Free / paid: carried by the capability ``has_chat_alerts`` of the plan. Without
it, connecting and testing are refused (403). Listing and disconnecting stay
open, so that a customer can always take an access back.
"""

import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_current_org
from app.api.no_echo import NoEchoRoute
from app.core.database import get_db
from app.core.paywall_dependencies import organization_has_chat_alerts
from app.core.rate_limit import limiter
from app.core.tenancy import get_owned_or_404
from app.domain.enums import TokenService
from app.domain.findings_service import utcnow
from app.models.notification import ChatChannel, NotificationRecipient
from app.models.organization import Organization
from app.models.user import User
from app.notifications import slack_app
from app.notifications.chat import (
    ChatError,
    connect_slack,
    connect_teams,
    disconnect,
    list_channels,
    open_services,
    try_channel,
)
from app.notifications.recipients import change_preferences
from app.notifications.tokens import check_slack_state, slack_state
from app.schemas.notification import (
    ChatChannelOut,
    ChatChannelsOut,
    DisconnectedOut,
    PreferencesIn,
    PreferencesOut,
    SlackFinishIn,
    SlackStartOut,
    TeamsConnectIn,
)
from app.services.organizations import EDITOR_ROLES, get_membership
from app.vault.crypto import VaultError

logger = logging.getLogger(__name__)

router = APIRouter(route_class=NoEchoRoute)

DbSession = Annotated[AsyncSession, Depends(get_db)]
CurrentOrg = Annotated[Organization, Depends(get_current_org)]
CurrentUser = Annotated[User, Depends(get_current_active_user)]

# Each of these calls writes in the channel of a customer.
CONNECT_LIMIT = "10/minute"


async def _is_editor(db: AsyncSession, organization: Organization, user: User) -> bool:
    member = await get_membership(db, organization.id, user.id)
    return not organization.is_demo and member is not None and member.role in EDITOR_ROLES


async def get_editor_org(
    db: DbSession, organization: CurrentOrg, user: CurrentUser
) -> Organization:
    """The current organization, for those who may manage its channels."""
    if organization.is_demo:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This is a demo organization: it sends no alert.",
        )
    if not await _is_editor(db, organization, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your role cannot manage the alert channels.",
        )
    return organization


EditorOrg = Annotated[Organization, Depends(get_editor_org)]


async def _require_plan(db: AsyncSession, organization: Organization) -> None:
    if not await organization_has_chat_alerts(db, organization.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, detail="plan_without_chat")


def _require_open(service: TokenService) -> None:
    if service not in open_services():
        raise HTTPException(status.HTTP_409_CONFLICT, detail="service_closed")


def _refusal(exc: Exception) -> HTTPException:
    """``detail`` is a code: the interface has the words, in both languages."""
    if isinstance(exc, VaultError):
        logger.error("Chat channels, token vault: %s", type(exc).__name__)
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="vault_unavailable")
    if isinstance(exc, slack_app.SlackError) or str(exc) in ("channel_gone", "channel_unreachable"):
        return HTTPException(status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


REFUSALS = (ChatError, slack_app.SlackError, VaultError)


def _out(channel: ChatChannel, recipient: NotificationRecipient) -> ChatChannelOut:
    return ChatChannelOut.model_validate(
        {
            "id": channel.id,
            "service": channel.service,
            "name": channel.name,
            "workspace_name": channel.workspace_name,
            "status": channel.status,
            "preferences": PreferencesOut(
                new_findings=recipient.wants_new_findings,
                snooze_expired=recipient.wants_snooze_expired,
                weekly_digest=recipient.wants_weekly_digest,
                locale=recipient.locale,
            ),
        }
    )


async def _load(
    db: AsyncSession, channel_id: uuid.UUID, organization: Organization
) -> tuple[ChatChannel, NotificationRecipient]:
    channel = await get_owned_or_404(db, ChatChannel, channel_id, organization.id)
    for known, recipient in await list_channels(db, organization.id):
        if known.id == channel.id:
            return known, recipient
    raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Not found")


@router.get("", response_model=ChatChannelsOut)
async def get_channels(
    db: DbSession, organization: CurrentOrg, user: CurrentUser
) -> ChatChannelsOut:
    return ChatChannelsOut.model_validate(
        {
            "available": not organization.is_demo
            and await organization_has_chat_alerts(db, organization.id),
            "can_edit": await _is_editor(db, organization, user),
            "services": [service.value for service in open_services()],
            "channels": [_out(*row) for row in await list_channels(db, organization.id)],
        }
    )


@router.post("/slack/start", response_model=SlackStartOut)
async def start_slack(db: DbSession, organization: EditorOrg, user: CurrentUser) -> SlackStartOut:
    """The Slack page where the user accepts and chooses one channel."""
    await _require_plan(db, organization)
    _require_open(TokenService.SLACK)
    state = slack_state(user.id, organization.id, utcnow())
    return SlackStartOut(url=slack_app.authorize_url(state))


@router.post("/slack/finish", response_model=ChatChannelOut, status_code=status.HTTP_201_CREATED)
@limiter.limit(CONNECT_LIMIT)
async def finish_slack(
    request: Request,
    response: Response,
    payload: SlackFinishIn,
    db: DbSession,
    organization: EditorOrg,
    user: CurrentUser,
) -> ChatChannelOut:
    await _require_plan(db, organization)
    _require_open(TokenService.SLACK)
    try:
        check_slack_state(payload.state, user.id, organization.id, utcnow())
    except ValueError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail="slack_expired") from None
    try:
        created = await connect_slack(
            db, organization, user, code=payload.code.get_secret_value(), locale=payload.locale
        )
    except REFUSALS as exc:
        await db.rollback()
        raise _refusal(exc) from None
    await db.commit()
    return _out(*created)


@router.post("/teams", response_model=ChatChannelOut, status_code=status.HTTP_201_CREATED)
@limiter.limit(CONNECT_LIMIT)
async def add_teams(
    request: Request,
    response: Response,
    payload: TeamsConnectIn,
    db: DbSession,
    organization: EditorOrg,
    user: CurrentUser,
) -> ChatChannelOut:
    """Sends a first message, and stores the address only if it is accepted."""
    await _require_plan(db, organization)
    _require_open(TokenService.TEAMS)
    try:
        created = await connect_teams(
            db, organization, user, name=payload.name, url=payload.url, locale=payload.locale
        )
    except REFUSALS as exc:
        await db.rollback()
        raise _refusal(exc) from None
    await db.commit()
    return _out(*created)


@router.patch("/{channel_id}", response_model=ChatChannelOut)
async def update_channel(
    channel_id: uuid.UUID,
    payload: PreferencesIn,
    db: DbSession,
    organization: EditorOrg,
    user: CurrentUser,
) -> ChatChannelOut:
    """What the channel receives, and in which language."""
    channel, recipient = await _load(db, channel_id, organization)
    changes = payload.model_dump(exclude_unset=True)
    if changes:
        await change_preferences(db, organization, user, recipient, changes)
    await db.commit()
    return _out(channel, recipient)


@router.post("/{channel_id}/test", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(CONNECT_LIMIT)
async def send_test(
    request: Request,
    response: Response,
    channel_id: uuid.UUID,
    db: DbSession,
    organization: EditorOrg,
    user: CurrentUser,
) -> None:
    channel, recipient = await _load(db, channel_id, organization)
    await _require_plan(db, organization)
    try:
        await try_channel(db, channel, recipient, user)
    except REFUSALS as exc:
        raise _refusal(exc) from None


@router.delete("/{channel_id}", response_model=DisconnectedOut)
async def remove_channel(
    channel_id: uuid.UUID, db: DbSession, organization: EditorOrg, user: CurrentUser
) -> DisconnectedOut:
    channel, _ = await _load(db, channel_id, organization)
    return DisconnectedOut(revoked=await disconnect(db, organization, user, channel, utcnow()))
