"""Signed links of the messages: confirm an address, unsubscribe.

They work without signing in, so each one allows a single thing for a single
recipient. They are not session tokens and open nothing else.
"""

import hashlib
import hmac
import uuid
from datetime import datetime, timedelta

from app.core.config import settings
from app.notifications.events import PREFERENCE_COLUMNS, EventType

CONFIRMATION_VALID_FOR = timedelta(days=7)
EMAIL_CHANGE_VALID_FOR = timedelta(hours=24)
SLACK_STATE_VALID_FOR = timedelta(minutes=10)  # as long as the code of Slack
_EPOCH = datetime(1970, 1, 1)


class InvalidLinkError(ValueError):
    """The link was altered, is too old, or was made for something else."""


def _sign(purpose: str, payload: str) -> str:
    message = f"notification-link|{purpose}|{payload}".encode()
    return hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()


def _make(purpose: str, recipient_id: uuid.UUID, value: str) -> str:
    payload = f"{recipient_id.hex}.{value}"
    return f"{payload}.{_sign(purpose, payload)}"


def _read(purpose: str, token: str) -> tuple[uuid.UUID, str]:
    payload, _, signature = token.rpartition(".")
    # Compared as bytes: compare_digest refuses text outside ASCII.
    if not hmac.compare_digest(signature.encode(), _sign(purpose, payload).encode()):
        raise InvalidLinkError("Invalid link")
    recipient, _, value = payload.partition(".")
    return uuid.UUID(recipient), value


def confirmation_token(recipient_id: uuid.UUID, now: datetime) -> str:
    expires = int((now + CONFIRMATION_VALID_FOR - _EPOCH).total_seconds())
    return _make("confirm", recipient_id, str(expires))


def read_confirmation_token(token: str, now: datetime) -> uuid.UUID:
    recipient_id, expires = _read("confirm", token)
    if (now - _EPOCH).total_seconds() > int(expires):
        raise InvalidLinkError("Expired link")
    return recipient_id


def unsubscribe_token(recipient_id: uuid.UUID, event: EventType) -> str:
    return _make("unsubscribe", recipient_id, event.value)


def read_unsubscribe_token(token: str) -> tuple[uuid.UUID, EventType]:
    recipient_id, value = _read("unsubscribe", token)
    event = EventType(value)
    if event not in PREFERENCE_COLUMNS:
        raise InvalidLinkError("Invalid link")
    return recipient_id, event


def slack_state(user_id: uuid.UUID, organization_id: uuid.UUID, now: datetime) -> str:
    """Sent to Slack and back. Only the user who started can finish.

    Without it, someone could make an administrator of another company connect
    their Slack to a foreign organization.
    """
    expires = int((now + SLACK_STATE_VALID_FOR - _EPOCH).total_seconds())
    return _make("slack", user_id, f"{expires}.{organization_id.hex}")


def check_slack_state(
    state: str, user_id: uuid.UUID, organization_id: uuid.UUID, now: datetime
) -> None:
    owner, value = _read("slack", state)
    expires, _, organization = value.partition(".")
    if owner != user_id or organization != organization_id.hex:
        raise InvalidLinkError("Invalid link")
    if (now - _EPOCH).total_seconds() > int(expires):
        raise InvalidLinkError("Expired link")


def email_change_token(user_id: uuid.UUID, address: str, now: datetime) -> str:
    """Made for one account and one address: it cannot prove another one."""
    expires = int((now + EMAIL_CHANGE_VALID_FOR - _EPOCH).total_seconds())
    return _make("email-change", user_id, f"{expires}.{address}")


def read_email_change_token(token: str, now: datetime) -> tuple[uuid.UUID, str]:
    user_id, value = _read("email-change", token)
    expires, _, address = value.partition(".")
    if (now - _EPOCH).total_seconds() > int(expires):
        raise InvalidLinkError("Expired link")
    return user_id, address
