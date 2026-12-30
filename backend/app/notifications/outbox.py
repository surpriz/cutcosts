"""Send what the events left to send: once, later, with retries.

An alert that a chat channel cannot take goes to the owners by email instead.

A message is claimed and committed before it leaves, so two workers never send
the same one. If a worker dies right after the mail server accepted a message,
that one message may go out twice: better than never.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.paywall_dependencies import organization_has_finding_details
from app.core.tenancy import scoped
from app.domain.enums import FindingStatus, TokenService
from app.models.finding import Finding
from app.models.notification import ChatChannel, NotificationDelivery, NotificationRecipient
from app.models.organization import Organization
from app.notifications.channels import CHANNELS
from app.notifications.channels.base import Channel, ChannelGoneError, DeliveryError
from app.notifications.content import build_message
from app.notifications.events import ChatStatus, DeliveryStatus, EventType
from app.notifications.routing import FRESH, Router, wants
from app.services import audit
from app.vault.service import TokenNotFoundError, use_token

logger = structlog.get_logger(__name__)

# Wait before the next try. The first one also covers a worker that died.
RETRY_AFTER = (
    timedelta(minutes=5),
    timedelta(minutes=15),
    timedelta(hours=1),
    timedelta(hours=4),
)
MAX_ATTEMPTS = len(RETRY_AFTER) + 1
KEEP_FOR = timedelta(days=90)
SENDER = "system:notifications"


async def enqueue(
    db: AsyncSession,
    recipient: NotificationRecipient,
    event: EventType,
    payload: dict[str, Any],
    now: datetime,
    dedup_key: str | None = None,
) -> bool:
    """Add a message to send. Flushes. False if the same one is already there."""
    key = f"{event.value}:{recipient.id}:{dedup_key or uuid.uuid4()}"
    known = await db.execute(
        select(NotificationDelivery.id).where(NotificationDelivery.dedup_key == key)
    )
    if known.first() is not None:
        return False
    db.add(
        NotificationDelivery(
            organization_id=recipient.organization_id,
            recipient_id=recipient.id,
            event_type=event.value,
            dedup_key=key,
            payload=payload,
            status=DeliveryStatus.PENDING.value,
            attempts=0,
            next_attempt_at=now,
            created_at=now,
        )
    )
    await db.flush()
    return True


async def enqueue_grouped(
    db: AsyncSession,
    event: EventType,
    findings: Iterable[tuple[uuid.UUID, Iterable[NotificationRecipient]]],
    now: datetime,
) -> set[uuid.UUID]:
    """One message per recipient, whatever the number of findings.

    Returns the members who get a message.
    """
    grouped: dict[uuid.UUID, list[str]] = defaultdict(list)
    recipients: dict[uuid.UUID, NotificationRecipient] = {}
    for finding_id, chosen in findings:
        for recipient in chosen:
            recipients[recipient.id] = recipient
            grouped[recipient.id].append(str(finding_id))
    for recipient_id, ids in grouped.items():
        await enqueue(db, recipients[recipient_id], event, {"finding_ids": ids}, now)
    return {r.user_id for r in recipients.values() if r.user_id is not None}


async def hand_over(
    db: AsyncSession,
    organization: Organization,
    alerts: Iterable[tuple[EventType, Iterable[str]]],
    now: datetime,
    instead_of: uuid.UUID | None = None,
) -> None:
    """Give to the owners the alerts a chat channel did not take. Flushes.

    ``alerts`` are (event, finding ids). A finding somebody else was chosen for
    is left out: they already got it. ``instead_of`` is the recipient that failed.
    """
    router = await Router.load(db, organization)
    for event, ids in alerts:
        rows = await db.execute(
            scoped(select(Finding.id, Finding.owner), Finding, organization.id).where(
                Finding.id.in_([uuid.UUID(value) for value in ids]),
                Finding.status == FindingStatus.OPEN.value,
            )
        )
        left = [
            (finding_id, router.owners(event))
            for finding_id, owner in rows.tuples().all()
            if all(r.id == instead_of for r in router.assigned(owner, event))
        ]
        await enqueue_grouped(db, event, left, now)


async def _hand_over_delivery(
    db: AsyncSession, delivery: NotificationDelivery, now: datetime
) -> None:
    ids = delivery.payload.get("finding_ids")
    organization = await db.get(Organization, delivery.organization_id)
    if ids and organization is not None:
        await hand_over(
            db,
            organization,
            [(EventType(delivery.event_type), ids)],
            now,
            instead_of=delivery.recipient_id,
        )


async def mark_broken(db: AsyncSession, channel: ChatChannel, reason: str) -> None:
    """Flushes."""
    if channel.status == ChatStatus.BROKEN.value:
        return
    channel.status = ChatStatus.BROKEN.value
    await audit.record(
        db,
        organization_id=channel.organization_id,
        actor=SENDER,
        action=audit.CHAT_CHANNEL_BROKEN,
        target=str(channel.id),
        details={"service": channel.service, "name": channel.name, "reason": reason},
    )
    await db.flush()


async def _give_up_on_channel(
    db: AsyncSession, delivery: NotificationDelivery, error: Exception, now: datetime
) -> None:
    """Let the owners know. The channel is to blame only if it refused the message."""
    recipient = await db.get(NotificationRecipient, delivery.recipient_id)
    if recipient is None or recipient.channel_id is None:
        return
    channel = await db.get(ChatChannel, recipient.channel_id, populate_existing=True)
    if channel is not None and isinstance(error, DeliveryError):
        await mark_broken(db, channel, type(error).__name__)
    await _hand_over_delivery(db, delivery, now)


async def _claim(db: AsyncSession, now: datetime) -> uuid.UUID | None:
    result = await db.execute(
        select(NotificationDelivery)
        .where(
            NotificationDelivery.status == DeliveryStatus.PENDING.value,
            NotificationDelivery.next_attempt_at <= now,
        )
        .order_by(NotificationDelivery.next_attempt_at, NotificationDelivery.id)
        .limit(1)
        .with_for_update(skip_locked=True),
        execution_options=FRESH,
    )
    delivery = result.scalar_one_or_none()
    if delivery is None:
        return None
    wait = RETRY_AFTER[min(delivery.attempts, len(RETRY_AFTER) - 1)]
    delivery.attempts += 1
    delivery.next_attempt_at = now + wait
    await db.commit()
    return delivery.id


async def _send(
    db: AsyncSession,
    delivery: NotificationDelivery,
    channels: Mapping[str, Channel],
    now: datetime,
) -> DeliveryStatus:
    """Everything is checked again: plan, membership, consent, preferences."""
    organization = await db.get(Organization, delivery.organization_id, populate_existing=True)
    recipient = await db.get(NotificationRecipient, delivery.recipient_id, populate_existing=True)
    if organization is None or recipient is None or organization.is_demo:
        return DeliveryStatus.SKIPPED
    if not await organization_has_finding_details(db, organization.id):
        return DeliveryStatus.SKIPPED

    event = EventType(delivery.event_type)
    router = await Router.load(db, organization)
    # The only message an address may get before it said yes is the question.
    address = (
        recipient.address if event is EventType.CONFIRM_ADDRESS else router.address_of(recipient)
    )
    if not address and recipient.channel_id is not None:
        # Broken, or no longer in the plan, since the alert was written.
        await _hand_over_delivery(db, delivery, now)
    if not address or not wants(recipient, event):
        return DeliveryStatus.SKIPPED
    message = await build_message(db, router, delivery, recipient, now)
    if message is None:
        return DeliveryStatus.SKIPPED
    # No transaction stays open while the mail server answers.
    await db.commit()
    if recipient.channel_id is not None:
        try:
            secret = await use_token(
                db,
                organization.id,
                TokenService(recipient.channel),
                slot=address,
                actor=SENDER,
                purpose=event.value,
            )
        except TokenNotFoundError:
            raise ChannelGoneError("no address") from None
        address = secret.get_secret_value()
    await channels[recipient.channel].send(address, message)
    return DeliveryStatus.SENT


async def deliver_due(
    db: AsyncSession,
    now: datetime,
    *,
    channels: Mapping[str, Channel] = CHANNELS,
    limit: int = 200,
) -> dict[str, int]:
    """Send what is due, one message at a time. Commits after each one."""
    counts = {"sent": 0, "skipped": 0, "retried": 0, "failed": 0}
    for _ in range(limit):
        delivery_id = await _claim(db, now)
        if delivery_id is None:
            break
        delivery = await db.get_one(NotificationDelivery, delivery_id)
        error: str | None = None
        try:
            status = await _send(db, delivery, channels, now)
        except Exception as exc:  # noqa: BLE001 - one bad message must not stop the others
            await db.rollback()
            error = type(exc).__name__
            delivery = await db.get_one(NotificationDelivery, delivery_id, populate_existing=True)
            final = isinstance(exc, ChannelGoneError) or delivery.attempts >= MAX_ATTEMPTS
            status = DeliveryStatus.FAILED if final else DeliveryStatus.PENDING
            if final:
                await _give_up_on_channel(db, delivery, exc, now)
        delivery.status = status.value
        if status is DeliveryStatus.SENT:
            delivery.sent_at = now
        await db.commit()
        counts["retried" if status is DeliveryStatus.PENDING else status.value] += 1
        logger.info(
            "notification.handled",
            delivery_id=str(delivery_id),
            event_type=delivery.event_type,
            status=status.value,
            error_type=error,
        )
    return counts


async def purge_old(db: AsyncSession, now: datetime) -> None:
    """Forget old messages. Flushes."""
    await db.execute(
        delete(NotificationDelivery).where(NotificationDelivery.created_at < now - KEEP_FOR)
    )
