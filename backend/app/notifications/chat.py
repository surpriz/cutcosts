"""Slack and Teams channels of an organization: connect, test, disconnect (V1-04).

The secrets go to the token vault and nowhere else: one webhook address per
channel, and one application token per Slack workspace, kept only to revoke it.
Calls to Slack and Teams are made outside any transaction.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime

import structlog
from pydantic import SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.tenancy import scoped
from app.domain.enums import CHAT_SERVICES, TokenService
from app.models.notification import (
    ChatChannel,
    NotificationDelivery,
    NotificationRecipient,
    NotificationRule,
)
from app.models.organization import Organization
from app.models.user import User
from app.notifications import slack_app
from app.notifications.channels import CHANNELS
from app.notifications.channels.base import ChannelGoneError, DeliveryError
from app.notifications.channels.teams import TeamsAddressError, check_teams_webhook
from app.notifications.content import connection_test
from app.notifications.events import ChatStatus, DeliveryStatus, EventType
from app.notifications.outbox import hand_over, mark_broken
from app.notifications.recipients import channel_label
from app.services import audit
from app.vault.crypto import VaultError
from app.vault.service import (
    TokenNotFoundError,
    add_token,
    find_token,
    replace_token,
    revoke_token,
    use_token,
)

logger = structlog.get_logger(__name__)

MAX_CHANNELS = 20
MAX_NAME_LENGTH = 100


class ChatError(ValueError):
    """Refused. The message is a code, translated by the interface."""


def open_services() -> list[TokenService]:
    """Services this server can connect."""
    return [
        service
        for service in TokenService
        if service in CHAT_SERVICES
        and service.value in settings.enabled_token_services
        and (service is not TokenService.SLACK or slack_app.is_configured())
    ]


def _clean_name(name: str) -> str:
    line = " ".join("".join(c if c.isprintable() else " " for c in name).split())
    return line[:MAX_NAME_LENGTH]


def _workspace_slot(workspace_id: str) -> str:
    return f"workspace:{workspace_id}"


async def list_channels(
    db: AsyncSession, organization_id: uuid.UUID
) -> Sequence[tuple[ChatChannel, NotificationRecipient]]:
    rows = await db.execute(
        scoped(
            select(ChatChannel, NotificationRecipient).join(
                NotificationRecipient, NotificationRecipient.channel_id == ChatChannel.id
            ),
            ChatChannel,
            organization_id,
        ).order_by(ChatChannel.created_at, ChatChannel.id)
    )
    return rows.tuples().all()


async def _lock(db: AsyncSession, organization_id: uuid.UUID) -> None:
    """One change at a time per organization, like the vault."""
    await db.execute(
        select(Organization.id).where(Organization.id == organization_id).with_for_update()
    )


async def _check_room(db: AsyncSession, organization_id: uuid.UUID) -> None:
    count = await db.execute(
        scoped(select(func.count(ChatChannel.id)), ChatChannel, organization_id)
    )
    if count.scalar_one() >= MAX_CHANNELS:
        raise ChatError("too_many_channels")


async def _store_secret(
    db: AsyncSession,
    organization_id: uuid.UUID,
    service: TokenService,
    slot: str,
    value: SecretStr,
    user: User,
) -> None:
    known = await find_token(db, organization_id, service, slot)
    if known is None:
        await add_token(db, organization_id, service, value, user_id=user.id, slot=slot)
    else:
        await replace_token(db, organization_id, known.id, value, user_id=user.id)


async def _create(
    db: AsyncSession,
    organization: Organization,
    user: User,
    channel: ChatChannel,
    url: SecretStr,
    locale: str,
) -> NotificationRecipient:
    db.add(channel)
    await db.flush()
    recipient = NotificationRecipient(
        id=uuid.uuid4(),
        organization_id=organization.id,
        channel=channel.service,
        channel_id=channel.id,
        locale=locale,
        wants_weekly_digest=False,
    )
    db.add(recipient)
    await _store_secret(
        db, organization.id, TokenService(channel.service), str(channel.id), url, user
    )
    return recipient


async def _record(db: AsyncSession, channel: ChatChannel, user: User, action: str) -> None:
    await audit.record(
        db,
        organization_id=channel.organization_id,
        actor=str(user.id),
        action=action,
        target=str(channel.id),
        details={"service": channel.service, "name": channel_label(channel)},
    )


async def connect_slack(
    db: AsyncSession, organization: Organization, user: User, *, code: str, locale: str
) -> tuple[ChatChannel, NotificationRecipient]:
    """Finish the installation started in Slack. Flushes.

    Connecting a channel again renews its address and keeps its rules.
    """
    organization_id = organization.id  # the rollback below forgets the object
    install = await slack_app.exchange_code(code)
    try:
        return await _store_slack(db, organization, user, install, locale)
    except (ChatError, VaultError):
        await db.rollback()
        if not await _workspace_in_use(db, organization_id, install.team_id):
            # We keep nothing: do not leave a working token behind.
            if not await _revoke_unless_shared(db, install.team_id, install.token):
                logger.warning("chat.unused_slack_token_not_revoked")
        raise


async def _store_slack(
    db: AsyncSession,
    organization: Organization,
    user: User,
    install: slack_app.SlackInstall,
    locale: str,
) -> tuple[ChatChannel, NotificationRecipient]:
    await _lock(db, organization.id)
    await _lock_workspace(db, install.team_id)
    found = await db.execute(
        scoped(
            select(ChatChannel, NotificationRecipient).join(
                NotificationRecipient, NotificationRecipient.channel_id == ChatChannel.id
            ),
            ChatChannel,
            organization.id,
        ).where(
            ChatChannel.service == TokenService.SLACK.value,
            ChatChannel.workspace_id == install.team_id,
            ChatChannel.external_id == install.channel_id,
        )
    )
    known = found.tuples().one_or_none()
    if known is None:
        await _check_room(db, organization.id)
        channel = ChatChannel(
            id=uuid.uuid4(),
            organization_id=organization.id,
            service=TokenService.SLACK.value,
            name=_clean_name(install.channel_name),
            workspace_id=install.team_id,
            workspace_name=_clean_name(install.team_name),
            external_id=install.channel_id,
            status=ChatStatus.CONNECTED.value,
            created_by=user.id,
        )
        recipient = await _create(db, organization, user, channel, install.webhook_url, locale)
    else:
        channel, recipient = known
        channel.name = _clean_name(install.channel_name)
        channel.workspace_name = _clean_name(install.team_name)
        channel.status = ChatStatus.CONNECTED.value
        await _store_secret(
            db, organization.id, TokenService.SLACK, str(channel.id), install.webhook_url, user
        )
    await _store_secret(
        db,
        organization.id,
        TokenService.SLACK,
        _workspace_slot(install.team_id),
        install.token,
        user,
    )
    await _record(db, channel, user, audit.CHAT_CHANNEL_CONNECTED)
    return channel, recipient


async def connect_teams(
    db: AsyncSession,
    organization: Organization,
    user: User,
    *,
    name: str,
    url: SecretStr,
    locale: str,
) -> tuple[ChatChannel, NotificationRecipient]:
    """Store a Workflows address, once it took a first message. Flushes."""
    label = _clean_name(name)
    if not label:
        raise ChatError("invalid")
    address = SecretStr(url.get_secret_value().strip())
    try:
        check_teams_webhook(address.get_secret_value())
    except TeamsAddressError as exc:
        raise ChatError(str(exc)) from None
    await _check_room(db, organization.id)
    await db.commit()  # No transaction stays open while Teams answers.
    await _send_test(TokenService.TEAMS, address, locale)

    await _lock(db, organization.id)
    await _check_room(db, organization.id)
    channel = ChatChannel(
        id=uuid.uuid4(),
        organization_id=organization.id,
        service=TokenService.TEAMS.value,
        name=label,
        status=ChatStatus.CONNECTED.value,
        created_by=user.id,
    )
    recipient = await _create(db, organization, user, channel, address, locale)
    await _record(db, channel, user, audit.CHAT_CHANNEL_CONNECTED)
    return channel, recipient


async def _send_test(service: TokenService, address: SecretStr, locale: str) -> None:
    try:
        await CHANNELS[service.value].send(address.get_secret_value(), connection_test(locale))
    except ChannelGoneError:
        raise ChatError("channel_gone") from None
    except DeliveryError:
        raise ChatError("channel_unreachable") from None


async def try_channel(
    db: AsyncSession, channel: ChatChannel, recipient: NotificationRecipient, user: User
) -> None:
    """Send a message now. The result decides if the channel gets its alerts. Commits."""
    service = TokenService(channel.service)
    error: ChatError | None = None
    await db.commit()
    try:
        address = await use_token(
            db,
            channel.organization_id,
            service,
            slot=str(channel.id),
            actor=str(user.id),
            purpose=EventType.TEST.value,
        )
        await _send_test(service, address, recipient.locale)
    except TokenNotFoundError:
        error = ChatError("channel_gone")
    except ChatError as exc:
        error = exc
    await db.refresh(channel)
    if error is None:
        channel.status = ChatStatus.CONNECTED.value
    elif str(error) == "channel_gone":
        await mark_broken(db, channel, "test")
    await _record(db, channel, user, audit.CHAT_CHANNEL_TESTED)
    await db.commit()
    if error is not None:
        raise error


async def disconnect(
    db: AsyncSession, organization: Organization, user: User, channel: ChatChannel, now: datetime
) -> bool:
    """Erase a channel and its address. Commits.

    The alerts still waiting for it go to the owners. With the last channel of
    a Slack workspace, the application token is revoked at Slack, then erased.
    Works without the vault key and on any plan: a customer can always leave.

    Returns False when the address still works at the service: Teams, which has
    no way to revoke it from here, a Slack workspace still used by another
    channel or another organization, or Slack that did not confirm.
    """
    service, channel_id, workspace_id = (
        TokenService(channel.service),
        channel.id,
        channel.workspace_id,
    )
    await _lock(db, organization.id)
    await _record(db, channel, user, audit.CHAT_CHANNEL_DISCONNECTED)
    await _erase_channel(db, organization, channel, now)
    await _erase_secret(db, organization.id, service, str(channel_id), user)
    others = await _workspace_in_use(db, organization.id, workspace_id)
    await db.commit()
    if service is not TokenService.SLACK or workspace_id is None or others:
        return False
    revoked = await _revoke_workspace(db, organization.id, workspace_id, str(user.id))
    await _lock(db, organization.id)
    if not await _workspace_in_use(db, organization.id, workspace_id):
        await _erase_secret(db, organization.id, service, _workspace_slot(workspace_id), user)
    await db.commit()
    return revoked


async def _erase_channel(
    db: AsyncSession, organization: Organization, channel: ChatChannel, now: datetime
) -> None:
    found = await db.execute(
        scoped(select(NotificationRecipient.id), NotificationRecipient, organization.id).where(
            NotificationRecipient.channel_id == channel.id
        )
    )
    ids = list(found.scalars().all())
    waiting = await db.execute(
        select(NotificationDelivery.event_type, NotificationDelivery.payload).where(
            NotificationDelivery.recipient_id.in_(ids),
            NotificationDelivery.status == DeliveryStatus.PENDING.value,
        )
    )
    alerts = [
        (EventType(event), payload["finding_ids"])
        for event, payload in waiting.tuples().all()
        if payload.get("finding_ids")
    ]
    await db.execute(delete(NotificationRule).where(NotificationRule.recipient_id.in_(ids)))
    await db.execute(delete(NotificationDelivery).where(NotificationDelivery.recipient_id.in_(ids)))
    await db.execute(delete(NotificationRecipient).where(NotificationRecipient.id.in_(ids)))
    await db.delete(channel)
    await db.flush()
    await hand_over(db, organization, alerts, now)


async def _erase_secret(
    db: AsyncSession, organization_id: uuid.UUID, service: TokenService, slot: str, user: User
) -> None:
    token = await find_token(db, organization_id, service, slot)
    if token is not None:
        await revoke_token(db, organization_id, token.id, user_id=user.id)


async def _workspace_in_use(
    db: AsyncSession, organization_id: uuid.UUID, workspace_id: str | None
) -> bool:
    if workspace_id is None:
        return False
    found = await db.execute(
        scoped(select(ChatChannel.id), ChatChannel, organization_id)
        .where(ChatChannel.workspace_id == workspace_id)
        .limit(1)
    )
    return found.first() is not None


async def _lock_workspace(db: AsyncSession, workspace_id: str) -> None:
    """Until the end of the transaction, across organizations: they share the token."""
    if db.get_bind().dialect.name == "postgresql":
        key = func.hashtextextended(f"slack-workspace:{workspace_id}", 0)
        await db.execute(select(func.pg_advisory_xact_lock(key)))


async def _revoke_unless_shared(
    db: AsyncSession,
    workspace_id: str,
    token: SecretStr,
    *,
    leaving: uuid.UUID | None = None,
) -> bool:
    """Revoke at Slack, unless an organization still uses this workspace. Commits.

    Slack gives one token per workspace: revoking it for one organization would
    cut the channels of the others. ``leaving`` is an organization about to be
    deleted, whose own channels do not count.
    """
    await _lock_workspace(db, workspace_id)
    # Across organizations on purpose: only whether there is one comes out.
    users = select(ChatChannel.id).where(
        ChatChannel.service == TokenService.SLACK.value, ChatChannel.workspace_id == workspace_id
    )
    if leaving is not None:
        users = users.where(ChatChannel.organization_id != leaving)
    shared = (await db.execute(users.limit(1))).first() is not None
    revoked = False
    if not shared:
        try:
            await slack_app.revoke(token)
            revoked = True
        except slack_app.SlackError:
            pass
    await db.commit()
    return revoked


async def _revoke_workspace(
    db: AsyncSession,
    organization_id: uuid.UUID,
    workspace_id: str,
    actor: str,
    *,
    leaving: uuid.UUID | None = None,
) -> bool:
    try:
        token = await use_token(
            db,
            organization_id,
            TokenService.SLACK,
            slot=_workspace_slot(workspace_id),
            actor=actor,
            purpose="revoke",
        )
    except VaultError:
        return False
    return await _revoke_unless_shared(db, workspace_id, token, leaving=leaving)


async def revoke_before_deletion(db: AsyncSession, organization_id: uuid.UUID) -> None:
    """Give the Slack accesses back before an organization is deleted. Commits.

    Never blocks the deletion: what Slack did not confirm is logged.
    """
    found = await db.execute(
        scoped(select(ChatChannel.workspace_id).distinct(), ChatChannel, organization_id).where(
            ChatChannel.workspace_id.is_not(None)
        )
    )
    for workspace_id in found.scalars().all():
        if workspace_id is not None and not await _revoke_workspace(
            db, organization_id, workspace_id, "system:deletion", leaving=organization_id
        ):
            logger.warning(
                "chat.slack_token_not_revoked_on_deletion", organization_id=str(organization_id)
            )
