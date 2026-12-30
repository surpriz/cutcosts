"""Who receives an alert about a resource.

The owner of a resource usually comes from a tag of the customer's cloud. It is
data, never an instruction (security rule 7.11): it is only ever *compared*
with what the organization declared. No message goes to an address because a tag
contains it.

1. the owner is the verified email address of a member: that member;
2. a routing rule matches it: its recipients, once they confirmed;
3. otherwise, or if nobody above wants this kind of alert: the owners of the
   organization.
"""

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import scoped
from app.domain.enums import MemberRole
from app.models.notification import NotificationRecipient, NotificationRule
from app.models.organization import Member, Organization
from app.models.user import User
from app.notifications.events import PREFERENCE_COLUMNS, ChannelName, EventType

FRESH = {"populate_existing": True}


def match_key(owner: str) -> str:
    """Same owner, whatever the case and the spaces."""
    return " ".join(owner.split()).lower()


def wants(recipient: NotificationRecipient, event: EventType) -> bool:
    column = PREFERENCE_COLUMNS.get(event)
    return column is None or bool(getattr(recipient, column))


async def member_recipient(
    db: AsyncSession, organization: Organization, user_id: uuid.UUID
) -> NotificationRecipient:
    """The recipient row of a member, created on first use. Flushes."""
    statement = scoped(select(NotificationRecipient), NotificationRecipient, organization.id).where(
        NotificationRecipient.user_id == user_id,
        NotificationRecipient.channel == ChannelName.EMAIL.value,
    )
    statement = statement.execution_options(**FRESH)
    found: NotificationRecipient | None = (await db.execute(statement)).scalar_one_or_none()
    if found is not None:
        return found
    created = NotificationRecipient(
        organization_id=organization.id,
        channel=ChannelName.EMAIL.value,
        user_id=user_id,
        locale=organization.locale,
    )
    try:
        async with db.begin_nested():
            db.add(created)
    except IntegrityError:
        # Created by another request in the meantime.
        existing: NotificationRecipient = (await db.execute(statement)).scalar_one()
        return existing
    return created


@dataclass
class Router:
    """The recipients and rules of one organization, loaded once."""

    organization: Organization
    # Active members with a verified address, by user id.
    members: dict[uuid.UUID, User] = field(default_factory=dict)
    by_user: dict[uuid.UUID, NotificationRecipient] = field(default_factory=dict)
    owner_ids: set[uuid.UUID] = field(default_factory=set)
    rules: dict[str, list[NotificationRecipient]] = field(default_factory=dict)

    @classmethod
    async def load(cls, db: AsyncSession, organization: Organization) -> "Router":
        """Always read again: a choice made a second ago counts."""
        router = cls(organization)
        await db.flush()
        members = await db.execute(
            scoped(
                select(User, Member.role).join(Member, Member.user_id == User.id),
                Member,
                organization.id,
            )
            .where(User.is_active.is_(True), User.email_verified.is_(True))
            .order_by(Member.created_at, Member.id),
            execution_options=FRESH,
        )
        for user, role in members.tuples().all():
            router.members[user.id] = user
            router.by_user[user.id] = await member_recipient(db, organization, user.id)
            if role == MemberRole.OWNER.value:
                router.owner_ids.add(user.id)

        rules = await db.execute(
            scoped(
                select(NotificationRule.match_key, NotificationRecipient).join(
                    NotificationRecipient,
                    (NotificationRecipient.id == NotificationRule.recipient_id)
                    & (NotificationRecipient.organization_id == NotificationRule.organization_id),
                ),
                NotificationRule,
                organization.id,
            ).order_by(NotificationRule.created_at, NotificationRule.id),
            execution_options=FRESH,
        )
        for key, recipient in rules.tuples().all():
            router.rules.setdefault(key, []).append(recipient)
        return router

    def address_of(self, recipient: NotificationRecipient) -> str | None:
        """Where to write, or None when this recipient may not be written to.

        A member who left, was disabled or has no verified address gets nothing.
        An outside address gets nothing before its holder confirmed it.
        """
        if recipient.organization_id != self.organization.id:
            return None
        if recipient.user_id is not None:
            user = self.members.get(recipient.user_id)
            return user.email if user else None
        return recipient.address if recipient.confirmed_at is not None else None

    def member_by_email(self, address: str) -> User | None:
        key = match_key(address)
        return next((u for u in self.members.values() if match_key(u.email) == key), None)

    def is_owner(self, recipient: NotificationRecipient) -> bool:
        return recipient.user_id in self.owner_ids

    def _reachable(
        self, recipients: list[NotificationRecipient], event: EventType
    ) -> list[NotificationRecipient]:
        return [r for r in recipients if self.address_of(r) and wants(r, event)]

    def owners(self, event: EventType) -> list[NotificationRecipient]:
        return self._reachable(
            [r for user_id, r in self.by_user.items() if user_id in self.owner_ids], event
        )

    def route(self, owner: str, event: EventType) -> list[NotificationRecipient]:
        member = self.member_by_email(owner)
        chosen = [self.by_user[member.id]] if member else self.rules.get(match_key(owner), [])
        return self._reachable(chosen, event) or self.owners(event)
