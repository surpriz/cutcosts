"""What people decide: routing rules, consent of an address, preferences.

Every change leaves an audit entry. Functions flush, the caller commits.
"""

import uuid
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import get_owned, scoped
from app.domain.findings_service import FindingRuleError, clean_owner
from app.models.notification import NotificationRecipient, NotificationRule
from app.models.organization import AuditLog, Organization
from app.models.user import User
from app.notifications.events import PREFERENCE_COLUMNS, ChannelName, EventType
from app.notifications.outbox import enqueue
from app.notifications.routing import Router, match_key
from app.notifications.tokens import (
    InvalidLinkError,
    read_confirmation_token,
    read_unsubscribe_token,
)
from app.services import audit

MAX_RULES = 50
# These messages go to people who asked for nothing yet.
MAX_CONFIRMATIONS_PER_DAY = 20
CONFIRMATION_INTERVAL = timedelta(hours=1)


class RuleError(ValueError):
    """The change is refused. The message is a code, translated by the interface."""


class TooManyRequestsError(RuleError):
    """A limit on the messages sent to strangers was reached."""


def recipient_status(recipient: NotificationRecipient) -> str:
    """``active``, ``pending`` (no answer yet) or ``declined``."""
    if recipient.user_id is not None or recipient.confirmed_at is not None:
        return "active"
    return "declined" if _declined(recipient) else "pending"


def _declined(recipient: NotificationRecipient) -> bool:
    return recipient.confirmed_at is None and not any(
        getattr(recipient, column) for column in PREFERENCE_COLUMNS.values()
    )


def _set_all(recipient: NotificationRecipient, wanted: bool) -> None:
    for column in PREFERENCE_COLUMNS.values():
        setattr(recipient, column, wanted)


async def list_rules(
    db: AsyncSession, organization_id: uuid.UUID
) -> list[tuple[NotificationRule, NotificationRecipient, str]]:
    """Rules with their recipient and its address, in alphabetical order."""
    rows = await db.execute(
        scoped(
            select(NotificationRule, NotificationRecipient, User.email)
            .join(
                NotificationRecipient,
                (NotificationRecipient.id == NotificationRule.recipient_id)
                & (NotificationRecipient.organization_id == NotificationRule.organization_id),
            )
            .outerjoin(User, User.id == NotificationRecipient.user_id),
            NotificationRule,
            organization_id,
        ).order_by(NotificationRule.match_key, NotificationRule.created_at)
    )
    return [
        (rule, recipient, recipient.address or email or "")
        for rule, recipient, email in rows.tuples().all()
    ]


async def _ask_confirmation(
    db: AsyncSession,
    organization: Organization,
    recipient: NotificationRecipient,
    user: User,
    now: datetime,
) -> bool:
    """Queue the question, unless it was just asked."""
    if (
        recipient.confirmation_sent_at is not None
        and now - recipient.confirmation_sent_at < CONFIRMATION_INTERVAL
    ):
        return False
    # Counted in the audit trail: deleting a rule does not reset the limit.
    asked = await db.execute(
        scoped(select(func.count(AuditLog.id)), AuditLog, organization.id).where(
            AuditLog.action == audit.NOTIFICATION_CONFIRMATION_SENT,
            AuditLog.at >= now - timedelta(days=1),
        )
    )
    if asked.scalar_one() >= MAX_CONFIRMATIONS_PER_DAY:
        raise TooManyRequestsError("daily_limit")
    recipient.confirmation_sent_at = now
    await enqueue(db, recipient, EventType.CONFIRM_ADDRESS, {"requested_by": str(user.id)}, now)
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.NOTIFICATION_CONFIRMATION_SENT,
        target=str(recipient.id),
        details={"address": recipient.address},
    )
    return True


async def add_rule(
    db: AsyncSession,
    organization: Organization,
    user: User,
    *,
    match: str,
    address: str,
    locale: str,
    now: datetime,
) -> tuple[NotificationRule, NotificationRecipient, str]:
    """Route an owner or a team to an address.

    The address of a member works at once. Any other one is asked first.
    """
    try:
        match_value = clean_owner(match)
    except FindingRuleError as exc:
        raise RuleError("invalid") from exc
    address = address.strip().lower()
    count = await db.execute(
        scoped(select(func.count(NotificationRule.id)), NotificationRule, organization.id)
    )
    if count.scalar_one() >= MAX_RULES:
        raise RuleError("too_many_rules")

    router = await Router.load(db, organization)
    member = router.member_by_email(address)
    if member is not None:
        recipient = router.by_user[member.id]
        address = member.email
    else:
        found = await db.execute(
            scoped(select(NotificationRecipient), NotificationRecipient, organization.id).where(
                NotificationRecipient.channel == ChannelName.EMAIL.value,
                NotificationRecipient.address == address,
            )
        )
        existing = found.scalar_one_or_none()
        if existing is not None and _declined(existing):
            raise RuleError("address_declined")
        recipient = existing or NotificationRecipient(
            id=uuid.uuid4(),
            organization_id=organization.id,
            channel=ChannelName.EMAIL.value,
            address=address,
            locale=locale,
        )
        if existing is None:
            db.add(recipient)
            await db.flush()

    known = await db.execute(
        scoped(select(NotificationRule.id), NotificationRule, organization.id).where(
            NotificationRule.match_key == match_key(match_value),
            NotificationRule.recipient_id == recipient.id,
        )
    )
    if known.first() is not None:
        raise RuleError("duplicate_rule")
    rule = NotificationRule(
        id=uuid.uuid4(),
        organization_id=organization.id,
        match_value=match_value,
        match_key=match_key(match_value),
        recipient_id=recipient.id,
    )
    db.add(rule)
    await db.flush()
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.NOTIFICATION_RULE_CREATED,
        target=str(rule.id),
        details={"match": match_value, "channel": recipient.channel, "address": address},
    )
    if recipient_status(recipient) == "pending":
        await _ask_confirmation(db, organization, recipient, user, now)
    return rule, recipient, address


async def ask_again(
    db: AsyncSession,
    organization: Organization,
    user: User,
    rule: NotificationRule,
    now: datetime,
) -> None:
    recipient = await get_owned(db, NotificationRecipient, rule.recipient_id, organization.id)
    if recipient is None or recipient_status(recipient) != "pending":
        raise RuleError("not_pending")
    if not await _ask_confirmation(db, organization, recipient, user, now):
        raise TooManyRequestsError("asked_recently")


async def remove_rule(
    db: AsyncSession, organization: Organization, user: User, rule: NotificationRule
) -> None:
    """Delete a rule, and an outside address no rule uses anymore."""
    recipient = await get_owned(db, NotificationRecipient, rule.recipient_id, organization.id)
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.NOTIFICATION_RULE_DELETED,
        target=str(rule.id),
        details={
            "match": rule.match_value,
            "address": recipient.address if recipient else None,
            "member": str(recipient.user_id) if recipient and recipient.user_id else None,
        },
    )
    await db.delete(rule)
    await db.flush()
    # A refusal is kept: adding the address again must not ask again.
    if recipient is None or recipient.user_id is not None or _declined(recipient):
        return
    used = await db.execute(
        scoped(select(NotificationRule.id), NotificationRule, organization.id)
        .where(NotificationRule.recipient_id == recipient.id)
        .limit(1)
    )
    if used.first() is None:
        await db.delete(recipient)
        await db.flush()


async def change_preferences(
    db: AsyncSession,
    organization: Organization,
    user: User,
    recipient: NotificationRecipient,
    changes: dict[str, Any],
) -> None:
    """``changes``: event names with a boolean, and ``locale``."""
    for name, value in changes.items():
        column = "locale" if name == "locale" else PREFERENCE_COLUMNS[EventType(name)]
        setattr(recipient, column, value)
    await db.flush()
    await audit.record(
        db,
        organization_id=organization.id,
        actor=str(user.id),
        action=audit.NOTIFICATION_PREFERENCES_CHANGED,
        target=str(recipient.id),
        details=changes,
    )


async def _from_link(db: AsyncSession, recipient_id: uuid.UUID) -> NotificationRecipient:
    # The signed link names the recipient: there is no session to scope by.
    recipient = await db.get(NotificationRecipient, recipient_id)
    if recipient is None:
        raise InvalidLinkError("Invalid link")
    return recipient


async def confirm_address(db: AsyncSession, token: str, now: datetime) -> None:
    recipient = await _from_link(db, read_confirmation_token(token, now))
    if recipient.confirmed_at is not None:
        return
    if _declined(recipient):
        # They changed their mind, from their own mailbox.
        _set_all(recipient, True)
    recipient.confirmed_at = now
    await db.flush()
    await audit.record(
        db,
        organization_id=recipient.organization_id,
        actor=f"recipient:{recipient.id}",
        action=audit.NOTIFICATION_ADDRESS_CONFIRMED,
        target=str(recipient.id),
        details={"address": recipient.address},
    )


async def unsubscribe(db: AsyncSession, token: str, *, everything: bool = False) -> EventType:
    """Turn off one kind of message, or all of them. Never turns anything on."""
    recipient_id, event = read_unsubscribe_token(token)
    recipient = await _from_link(db, recipient_id)
    if everything:
        _set_all(recipient, False)
    else:
        setattr(recipient, PREFERENCE_COLUMNS[event], False)
    if not any(getattr(recipient, column) for column in PREFERENCE_COLUMNS.values()):
        # Nothing wanted anymore: an outside address takes its consent back.
        recipient.confirmed_at = None
    await db.flush()
    await audit.record(
        db,
        organization_id=recipient.organization_id,
        actor=f"recipient:{recipient.id}",
        action=audit.NOTIFICATION_UNSUBSCRIBED,
        target=str(recipient.id),
        details={"event": event.value, "everything": everything},
    )
    return event
