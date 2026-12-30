"""Send what the events left to send: once, later, with retries.

A message is claimed and committed before it leaves, so two workers never send
the same one. If a worker dies right after the mail server accepted a message,
that one message may go out twice: better than never.
"""

import uuid
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.paywall_dependencies import organization_has_finding_details
from app.models.notification import NotificationDelivery, NotificationRecipient
from app.models.organization import Organization
from app.notifications.channels import CHANNELS
from app.notifications.channels.base import Channel
from app.notifications.content import build_message
from app.notifications.events import DeliveryStatus, EventType
from app.notifications.routing import FRESH, Router, wants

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
    if not address or not wants(recipient, event):
        return DeliveryStatus.SKIPPED
    message = await build_message(db, router, delivery, recipient, now)
    if message is None:
        return DeliveryStatus.SKIPPED
    # No transaction stays open while the mail server answers.
    await db.commit()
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
            status = (
                DeliveryStatus.FAILED
                if delivery.attempts >= MAX_ATTEMPTS
                else DeliveryStatus.PENDING
            )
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
