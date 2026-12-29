"""Change of email address, in two steps (V1-04).

Alerts are routed by verified address, so a new one counts only once proven:
- the link goes to the new address and names it: it proves nothing else;
- it is used by a click, never by opening it: mail scanners open every link;
- it needs the session of the account that asked: the holder of a mailbox
  cannot be tricked into giving it to a stranger's account;
- asking needs the current password: this address resets the password, so a
  stolen session alone must not be able to move it.
"""

from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_active_user, get_current_org
from app.core.database import get_db
from app.core.rate_limit import limiter
from app.core.security import verify_password
from app.crud import user as user_crud
from app.domain.findings_service import utcnow
from app.models.organization import Organization
from app.models.user import User
from app.notifications.channels.base import DeliveryError
from app.notifications.channels.email import EmailChannel
from app.notifications.content import Message, page_url
from app.notifications.routing import member_recipient
from app.notifications.texts import Words
from app.notifications.tokens import (
    InvalidLinkError,
    email_change_token,
    read_email_change_token,
)

router = APIRouter()
logger = structlog.get_logger(__name__)

DbSession = Annotated[AsyncSession, Depends(get_db)]
CurrentOrg = Annotated[Organization, Depends(get_current_org)]
CurrentUser = Annotated[User, Depends(get_current_active_user)]

# Per account: each request writes to an address its holder did not give us.
REQUEST_LIMIT = "5/day"
CONFIRM_LIMIT = "20/hour"


class EmailChangeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: EmailStr
    current_password: str = Field(min_length=1, max_length=100)


class EmailChangeConfirm(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=500)


def _taken() -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")


@router.post("/me/email", status_code=status.HTTP_202_ACCEPTED)
@limiter.limit(REQUEST_LIMIT)
async def request_email_change(
    request: Request,
    response: Response,
    payload: EmailChangeIn,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
) -> dict[str, str]:
    """Send a link to the new address. The current one stays in use."""
    if user.hashed_password is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This account signs in with Google: its address comes from Google",
        )
    if not verify_password(payload.current_password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect"
        )
    if await user_crud.get_user_by_email(db, payload.email):
        raise _taken()
    words = Words((await member_recipient(db, organization, user.id)).locale)
    user.pending_email = payload.email
    await db.commit()

    token = email_change_token(user.id, payload.email, utcnow())
    try:
        # The name of the account is left out: anyone can type anything there.
        await EmailChannel().send(
            payload.email,
            Message(
                locale=words.locale,
                subject=words("email_change.subject"),
                title=words("email_change.title"),
                intro=words("email_change.intro", current=user.email),
                facts=(words("email_change.expires"),),
                button=words("email_change.button"),
                button_url=page_url("/auth/confirm-email", token=token),
            ),
        )
    except DeliveryError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The confirmation email could not be sent. Try again later.",
        ) from exc
    return {"message": "Open the link sent to the new address to finish."}


@router.post("/me/email/confirm", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit(CONFIRM_LIMIT)
async def confirm_email_change(
    request: Request,
    response: Response,
    payload: EmailChangeConfirm,
    db: DbSession,
    organization: CurrentOrg,
    user: CurrentUser,
) -> None:
    """Use the new address, if this link was made for this account and address."""
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid or expired link"
    )
    try:
        user_id, address = read_email_change_token(payload.token, utcnow())
    except InvalidLinkError as exc:
        raise invalid from exc
    if user_id != user.id:
        raise invalid

    previous, recipient = user.email, await member_recipient(db, organization, user.id)
    words = Words(recipient.locale)
    try:
        # One statement: a request for another address made meanwhile wins, and
        # a link works once.
        changed = await db.execute(
            update(User)
            .where(User.id == user_id, User.pending_email == address)
            .values(
                email=address,
                pending_email=None,
                # Links already sent to the old address must not open the account.
                password_reset_token=None,
                password_reset_token_expires_at=None,
                email_verification_token=None,
                verification_token_expires_at=None,
            )
            .returning(User.id)
        )
        done = changed.first() is not None
        await db.commit()
    except IntegrityError as exc:
        await db.rollback()
        raise _taken() from exc
    if not done:
        raise invalid
    logger.info("auth.email_changed", user_id=str(user_id))

    try:
        await EmailChannel().send(
            previous,
            Message(
                locale=words.locale,
                subject=words("email_changed.subject"),
                title=words("email_changed.title"),
                intro=words("email_changed.intro"),
                button=words("button"),
                button_url=page_url("/auth/login"),
            ),
        )
    except DeliveryError:
        # The change is done: a mail server down does not undo it.
        logger.error("auth.email_change_notice_failed", user_id=str(user_id))
