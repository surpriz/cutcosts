"""Build the message of a delivery, the same for every channel.

Built when it is sent, from ids: a finding fixed, ignored or snoozed in the
meantime is not announced. Returns None when nothing is left to say.
Resource names come from the customer's cloud: channels must escape them.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Required, TypedDict
from urllib.parse import urlencode

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.tenancy import scoped
from app.domain.enums import (
    ACCOUNT_RESOURCE_TYPE,
    ACTIVE_FINDING_STATUSES,
    FindingStatus,
    Severity,
)
from app.domain.money import Money, UnknownCurrencyError, convert
from app.models.finding import Control, Finding, Resource
from app.models.notification import NotificationDelivery, NotificationRecipient
from app.models.user import User
from app.notifications.events import PREFERENCE_COLUMNS, EventType
from app.notifications.routing import Router
from app.notifications.texts import Words
from app.notifications.tokens import confirmation_token, unsubscribe_token
from app.reports.plain_language import plain_text
from app.services.fx_rates import stored_fx_rates
from app.services.health_score import latest_health_score
from app.services.organizations import get_default_client

MAX_ITEMS = 10
MAX_CHAT_ITEMS = 5
WEEKLY_ITEMS = 3
MAX_NAME_LENGTH = 120
WEEK = timedelta(days=7)
URGENT = (Severity.CRITICAL.value, Severity.HIGH.value)
_ACTIVE = [status.value for status in ACTIVE_FINDING_STATUSES]


@dataclass(frozen=True)
class MessageItem:
    title: str
    detail: str
    url: str | None = None


@dataclass(frozen=True)
class Message:
    locale: str
    subject: str
    title: str
    intro: str
    button: str
    button_url: str
    facts: tuple[str, ...] = ()
    items_title: str | None = None
    items: tuple[MessageItem, ...] = ()
    more: str | None = None
    footer: str | None = None
    unsubscribe: str | None = None
    # Page with a button, for people. Mail scanners open links: opening it does nothing.
    unsubscribe_url: str | None = None
    # Called directly by mail clients (RFC 8058).
    one_click_url: str | None = None


def page_url(path: str, **query: str) -> str:
    suffix = f"?{urlencode(query)}" if query else ""
    return f"{settings.FRONTEND_URL.rstrip('/')}{path}{suffix}"


def _plain(text: str) -> str:
    """One printable line, not too long: the text comes from a cloud account."""
    line = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return line if len(line) <= MAX_NAME_LENGTH else f"{line[: MAX_NAME_LENGTH - 1]}…"


def _rows(organization_id: uuid.UUID) -> Select[tuple[Finding, Resource, Control]]:
    statement = (
        select(Finding, Resource, Control)
        .join(
            Resource,
            (Resource.id == Finding.resource_id)
            & (Resource.organization_id == Finding.organization_id),
        )
        .join(Control, Control.id == Finding.control_id)
        .order_by(Finding.priority_score.desc(), Finding.id)
    )
    return scoped(statement, Finding, organization_id)


def _item(words: Words, finding: Finding, resource: Resource, control: Control) -> MessageItem:
    title = control.title_fr if words.locale == "fr" else control.title_en
    details = [_plain(resource.name or resource.resource_id)]
    if resource.region:
        details.append(_plain(resource.region))
    details.append(words(f"environment.{finding.environment}"))
    if finding.monthly_saving > 0:
        saving = Money(finding.monthly_saving, finding.currency)
        details.append(words("item.saving", amount=words.money(saving)))
    return MessageItem(f"{words(f'severity.{finding.severity}')} · {title}", " · ".join(details))


def masked(identifier: str) -> str:
    """The end of an identifier: enough to recognize it, useless to anyone else."""
    kept = "".join(c for c in identifier if c.isascii() and (c.isalnum() or c in "-_"))
    return f"…{kept[-4:]}" if len(kept) >= 8 else "…"


def _chat_item(words: Words, finding: Finding, resource: Resource, control: Control) -> MessageItem:
    """For a whole channel: what, how much, and the page. No name, no full id, no fix."""
    title = control.title_fr if words.locale == "fr" else control.title_en
    details = []
    if finding.monthly_saving > 0:
        saving = Money(finding.monthly_saving, finding.currency)
        details.append(words("item.saving", amount=words.money(saving)))
    elif finding.monthly_cost > 0:
        cost = Money(finding.monthly_cost, finding.currency)
        details.append(words("item.cost", amount=words.money(cost)))
    details.append(words(f"environment.{finding.environment}"))
    if resource.region:
        details.append(_plain(resource.region))
    if resource.resource_type != ACCOUNT_RESOURCE_TYPE:
        details.append(words("item.masked", tail=masked(resource.resource_id)))
    why = plain_text(control.id, words.locale, title, title).why
    lines = [why] if why else []
    lines.append(" · ".join(details))
    return MessageItem(
        f"{words(f'severity.{finding.severity}')} · {title}",
        "\n".join(lines),
        url=page_url("/dashboard/findings", finding=str(finding.id)),
    )


def _items(
    words: Words, recipient: NotificationRecipient, rows: Sequence[Any]
) -> tuple[MessageItem, ...]:
    build = _item if recipient.channel_id is None else _chat_item
    return tuple(build(words, *row) for row in rows)


class _Links(TypedDict, total=False):
    button: Required[str]
    button_url: Required[str]
    footer: str
    unsubscribe: str
    unsubscribe_url: str
    one_click_url: str


def _links(words: Words, recipient: NotificationRecipient, event: EventType) -> _Links:
    if recipient.channel_id is not None:
        # No unsubscribe link: anyone in the channel could use it for the others.
        return {"button": words("button"), "button_url": page_url("/dashboard/findings")}
    token = unsubscribe_token(recipient.id, event)
    api = (settings.CUTCOSTS_API_URL or settings.FRONTEND_URL).rstrip("/")
    query = urlencode({"token": token})
    return {
        "button": words("button"),
        "button_url": page_url("/dashboard/findings"),
        "footer": words("footer.member" if recipient.user_id else "footer.outside"),
        "unsubscribe": words("unsubscribe"),
        "unsubscribe_url": page_url("/notifications/unsubscribe", token=token),
        "one_click_url": (
            f"{api}{settings.API_V1_PREFIX}/notifications/unsubscribe/one-click?{query}"
        ),
    }


async def _finding_list(
    db: AsyncSession,
    organization_id: uuid.UUID,
    delivery: NotificationDelivery,
    recipient: NotificationRecipient,
    event: EventType,
) -> Message | None:
    words = Words(recipient.locale)
    ids = [uuid.UUID(value) for value in delivery.payload["finding_ids"]]
    rows = (
        await db.execute(
            _rows(organization_id).where(
                Finding.id.in_(ids), Finding.status == FindingStatus.OPEN.value
            )
        )
    ).all()
    if not rows:
        return None
    count, key = len(rows), "new" if event is EventType.NEW_FINDINGS else "snooze"
    shown = MAX_ITEMS if recipient.channel_id is None else MAX_CHAT_ITEMS
    hidden = count - shown
    return Message(
        locale=words.locale,
        subject=f"{words.plural(f'{key}.subject', count)} - CutCosts",
        title=words.plural(f"{key}.title", count),
        intro=words(f"{key}.intro"),
        items=_items(words, recipient, rows[:shown]),
        more=words.plural("more", hidden) if hidden > 0 else None,
        **_links(words, recipient, event),
    )


async def owners_routed_to(
    db: AsyncSession, router: Router, recipient: NotificationRecipient
) -> list[str]:
    """The ``owner`` values whose weekly summary goes to this recipient."""
    owners = await db.execute(
        scoped(select(Finding.owner).distinct(), Finding, router.organization.id)
    )
    return [
        owner
        for owner in owners.scalars()
        if recipient in router.route(owner, EventType.WEEKLY_DIGEST)
    ]


async def _weekly_digest(
    db: AsyncSession, router: Router, recipient: NotificationRecipient, now: datetime
) -> Message | None:
    """The whole organization for its owners, their own resources for the others."""
    words = Words(recipient.locale)
    organization = router.organization
    everything = router.is_owner(recipient)
    scope: list[ColumnElement[bool]] = []
    if not everything:
        scope = [Finding.owner.in_(await owners_routed_to(db, router, recipient))]

    async def count(*conditions: ColumnElement[bool]) -> int:
        statement = scoped(select(func.count(Finding.id)), Finding, organization.id)
        return int((await db.execute(statement.where(*scope, *conditions))).scalar_one())

    active = Finding.status.in_(_ACTIVE)
    still_open = await count(active)
    new = await count(active, Finding.first_seen_at >= now - WEEK)
    resolved = await count(Finding.resolved_at >= now - WEEK)
    if not (still_open or resolved):
        return None

    facts = []
    client = await get_default_client(db, organization.id) if everything else None
    score = await latest_health_score(db, client) if client else None
    if score is not None:
        facts.append(words("weekly.score", score=score.score))
        if score.partial or score.checks_incomplete:
            facts.append(words("weekly.partial"))
    urgent = await count(active, Finding.severity.in_(URGENT))
    facts.append(words("weekly.open", count=still_open, urgent=urgent))

    savings = await db.execute(
        scoped(select(Finding.currency, func.sum(Finding.monthly_saving)), Finding, organization.id)
        .where(*scope, active, Finding.monthly_saving > 0)
        .group_by(Finding.currency)
    )
    fx = await stored_fx_rates(db)
    total = Money.zero(organization.display_currency)
    try:
        for currency, amount in savings.tuples().all():
            total += convert(Money(amount, currency), organization.display_currency, fx)
    except UnknownCurrencyError:
        pass  # No rate: say nothing rather than a wrong total.
    else:
        if total.amount > 0:
            facts.append(words("weekly.saving", amount=words.money(total)))
    facts.append(words("weekly.new", count=new))
    facts.append(words("weekly.resolved", count=resolved))

    top = await db.execute(
        _rows(organization.id)
        .where(*scope, Finding.status == FindingStatus.OPEN.value)
        .limit(WEEKLY_ITEMS)
    )
    items = _items(words, recipient, top.all())
    return Message(
        locale=words.locale,
        subject=f"{words('weekly.subject')} - CutCosts",
        title=words("weekly.title"),
        intro=words("weekly.intro.all" if everything else "weekly.intro.scoped"),
        facts=tuple(facts),
        items_title=words("weekly.top") if items else None,
        items=items,
        **_links(words, recipient, EventType.WEEKLY_DIGEST),
    )


async def _confirmation(
    db: AsyncSession,
    router: Router,
    delivery: NotificationDelivery,
    recipient: NotificationRecipient,
    now: datetime,
) -> Message | None:
    if recipient.confirmed_at is not None:
        return None
    words = Words(recipient.locale)
    sender: User | None = router.members.get(uuid.UUID(delivery.payload["requested_by"]))
    # Only a verified address: a name can be anything, and this goes to a stranger.
    name = sender.email if sender else words("confirm.unknown_sender")
    return Message(
        locale=words.locale,
        subject=f"{words('confirm.subject')} - CutCosts",
        title=words("confirm.title"),
        intro=words("confirm.intro", sender=name),
        facts=(words("confirm.expires"),),
        button=words("confirm.button"),
        button_url=page_url("/notifications/confirm", token=confirmation_token(recipient.id, now)),
    )


def connection_test(locale: str) -> Message:
    """The message of a new connection and of the test button. No data in it."""
    words = Words(locale)
    return Message(
        locale=words.locale,
        subject=words("test.title"),
        title=words("test.title"),
        intro=words("test.intro"),
        button=words("button"),
        button_url=page_url("/dashboard/settings"),
    )


async def build_message(
    db: AsyncSession,
    router: Router,
    delivery: NotificationDelivery,
    recipient: NotificationRecipient,
    now: datetime,
) -> Message | None:
    event = EventType(delivery.event_type)
    if event is EventType.CONFIRM_ADDRESS:
        return await _confirmation(db, router, delivery, recipient, now)
    assert event in PREFERENCE_COLUMNS  # every alert can be turned off
    if event is EventType.WEEKLY_DIGEST:
        return await _weekly_digest(db, router, recipient, now)
    return await _finding_list(db, router.organization.id, delivery, recipient, event)
