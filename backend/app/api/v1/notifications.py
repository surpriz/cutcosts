"""Alert settings: preferences, routing rules, links received by email (V1-04).

Free / paid: alerts are paid. A free account reads its settings, changes its
own preferences and can still delete a rule, but cannot add one (403) and does
not see the owners read on its resources.

The confirm and unsubscribe routes work without signing in: a signed link
allows one thing for one recipient. They only answer to POST, because mail
scanners open every link they see.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_current_org
from app.core.database import get_db
from app.core.paywall_dependencies import get_paywall_context, organization_has_chat_alerts
from app.core.rate_limit import rate_limit_by_ip
from app.core.tenancy import get_owned_or_404, scoped
from app.domain.enums import ACTIVE_FINDING_STATUSES, UNASSIGNED_OWNER
from app.domain.findings_service import utcnow
from app.models.finding import Finding
from app.models.notification import ChatChannel, NotificationRecipient, NotificationRule
from app.models.organization import Organization
from app.models.user import User
from app.notifications.events import ChatStatus
from app.notifications.recipients import (
    RuleError,
    TooManyRequestsError,
    add_channel_rule,
    add_rule,
    ask_again,
    change_preferences,
    confirm_address,
    list_rules,
    recipient_status,
    remove_rule,
    unsubscribe,
)
from app.notifications.routing import member_recipient
from app.notifications.tokens import InvalidLinkError
from app.schemas.notification import (
    LinkIn,
    NotificationSettingsOut,
    PreferencesIn,
    PreferencesOut,
    RuleIn,
    RuleOut,
    UnsubscribeIn,
    UnsubscribeOut,
)
from app.schemas.paywall import PaywallContext
from app.services.organizations import EDITOR_ROLES, get_membership

router = APIRouter()

DbSession = Annotated[AsyncSession, Depends(get_db)]
CurrentOrg = Annotated[Organization, Depends(get_current_org)]
CurrentUser = Annotated[User, Depends(get_current_active_user)]
Paywall = Annotated[PaywallContext, Depends(get_paywall_context)]

LINK_LIMIT = "20/minute"
KNOWN_OWNERS = 100


async def _is_editor(db: AsyncSession, organization: Organization, user: User) -> bool:
    member = await get_membership(db, organization.id, user.id)
    return member is not None and member.role in EDITOR_ROLES


async def _require_editor(db: AsyncSession, organization: Organization, user: User) -> None:
    if organization.is_demo:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This is a demo organization: it sends no alert.",
        )
    if not await _is_editor(db, organization, user):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Your role cannot change the alert rules.",
        )


def _require_paid(paywall: PaywallContext) -> None:
    if not paywall.can_view_details:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Alerts require a paid plan."
        )


def _refusal(exc: RuleError) -> HTTPException:
    """``detail`` is a code: the interface has the words, in both languages."""
    code = (
        status.HTTP_429_TOO_MANY_REQUESTS
        if isinstance(exc, TooManyRequestsError)
        else status.HTTP_422_UNPROCESSABLE_ENTITY
    )
    return HTTPException(status_code=code, detail=str(exc))


def _preferences(recipient: NotificationRecipient) -> PreferencesOut:
    return PreferencesOut(
        new_findings=recipient.wants_new_findings,
        snooze_expired=recipient.wants_snooze_expired,
        weekly_digest=recipient.wants_weekly_digest,
        locale=recipient.locale,
    )


def _rule(
    rule: NotificationRule,
    recipient: NotificationRecipient,
    address: str,
    rule_status: str | None = None,
) -> RuleOut:
    return RuleOut.model_validate(
        {
            "id": rule.id,
            "match": rule.match_value,
            "address": address,
            "channel": recipient.channel,
            "status": rule_status or recipient_status(recipient),
            "is_member": recipient.user_id is not None,
        }
    )


@router.get("/settings", response_model=NotificationSettingsOut)
async def get_settings(
    db: DbSession, organization: CurrentOrg, user: CurrentUser, paywall: Paywall
) -> NotificationSettingsOut:
    recipient = await member_recipient(db, organization, user.id)
    owners: list[str] = []
    if paywall.can_view_details:
        result = await db.execute(
            scoped(select(Finding.owner).distinct(), Finding, organization.id)
            .where(
                Finding.status.in_([s.value for s in ACTIVE_FINDING_STATUSES]),
                Finding.owner != UNASSIGNED_OWNER,
            )
            .order_by(Finding.owner)
            .limit(KNOWN_OWNERS)
        )
        owners = list(result.scalars().all())
    rules = await list_rules(db, organization.id)
    can_edit = not organization.is_demo and await _is_editor(db, organization, user)
    await db.commit()
    return NotificationSettingsOut(
        available=paywall.can_view_details and not organization.is_demo,
        can_edit_rules=can_edit,
        preferences=_preferences(recipient),
        rules=[_rule(*row) for row in rules],
        known_owners=owners,
    )


@router.patch("/preferences", response_model=PreferencesOut)
async def update_preferences(
    payload: PreferencesIn, db: DbSession, organization: CurrentOrg, user: CurrentUser
) -> PreferencesOut:
    """The caller's own choices. Nobody can change those of someone else."""
    recipient = await member_recipient(db, organization, user.id)
    changes = payload.model_dump(exclude_unset=True)
    if changes:
        await change_preferences(db, organization, user, recipient, changes)
    await db.commit()
    return _preferences(recipient)


@router.post("/rules", response_model=RuleOut, status_code=status.HTTP_201_CREATED)
async def create_rule(
    payload: RuleIn,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> RuleOut:
    """Send the alerts of an owner or a team to an address or a chat channel."""
    _require_paid(paywall)
    await _require_editor(db, organization, user)
    if payload.channel_id is not None:
        channel = await get_owned_or_404(db, ChatChannel, payload.channel_id, organization.id)
        if not await organization_has_chat_alerts(db, organization.id):
            raise HTTPException(status.HTTP_403_FORBIDDEN, detail="plan_without_chat")
        try:
            row = await add_channel_rule(
                db, organization, user, match=payload.match, channel=channel
            )
        except RuleError as exc:
            await db.rollback()
            raise _refusal(exc) from exc
        rule_status = "broken" if channel.status == ChatStatus.BROKEN.value else None
        await db.commit()
        return _rule(*row, rule_status)
    assert payload.address is not None  # one of the two, checked by the schema
    try:
        created = await add_rule(
            db,
            organization,
            user,
            match=payload.match,
            address=payload.address,
            locale=payload.locale,
            now=utcnow(),
        )
    except RuleError as exc:
        await db.rollback()
        raise _refusal(exc) from exc
    await db.commit()
    return _rule(*created)


@router.post("/rules/{rule_id}/resend", status_code=status.HTTP_204_NO_CONTENT)
async def resend_confirmation(
    rule_id: uuid.UUID,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
    paywall: Paywall,
) -> None:
    rule = await get_owned_or_404(db, NotificationRule, rule_id, organization.id)
    _require_paid(paywall)
    await _require_editor(db, organization, user)
    try:
        await ask_again(db, organization, user, rule, utcnow())
    except RuleError as exc:
        await db.rollback()
        raise _refusal(exc) from exc
    await db.commit()


@router.delete("/rules/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_rule(
    rule_id: uuid.UUID, db: DbSession, organization: CurrentOrg, user: CurrentUser
) -> None:
    rule = await get_owned_or_404(db, NotificationRule, rule_id, organization.id)
    await _require_editor(db, organization, user)
    await remove_rule(db, organization, user, rule)
    await db.commit()


def _bad_link(exc: InvalidLinkError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post("/confirm", status_code=status.HTTP_204_NO_CONTENT)
@rate_limit_by_ip(LINK_LIMIT)
async def confirm(request: Request, response: Response, payload: LinkIn, db: DbSession) -> None:
    """The holder of an outside address agrees to receive alerts."""
    try:
        await confirm_address(db, payload.token, utcnow())
    except InvalidLinkError as exc:
        raise _bad_link(exc) from exc
    await db.commit()


@router.post("/unsubscribe", response_model=UnsubscribeOut)
@rate_limit_by_ip(LINK_LIMIT)
async def unsubscribe_from_page(
    request: Request, response: Response, payload: UnsubscribeIn, db: DbSession
) -> UnsubscribeOut:
    try:
        event = await unsubscribe(db, payload.token, everything=payload.everything)
    except InvalidLinkError as exc:
        raise _bad_link(exc) from exc
    await db.commit()
    return UnsubscribeOut(event=event.value, everything=payload.everything)


@router.post("/unsubscribe/one-click", status_code=status.HTTP_204_NO_CONTENT)
@rate_limit_by_ip(LINK_LIMIT)
async def unsubscribe_one_click(
    request: Request,
    response: Response,
    db: DbSession,
    token: Annotated[str, Query(min_length=1, max_length=300)],
) -> None:
    """Called by mail clients, from the List-Unsubscribe header (RFC 8058)."""
    try:
        await unsubscribe(db, token)
    except InvalidLinkError as exc:
        raise _bad_link(exc) from exc
    await db.commit()
