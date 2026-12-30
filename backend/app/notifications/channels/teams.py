"""Teams channel: a Workflows webhook, created by the customer in Teams.

https://learn.microsoft.com/microsoftteams/platform/webhooks-and-connectors/how-to/connectors-using

Its URL is given by the customer and called from our server, so only Microsoft
hosts are accepted. Teams answers before the card is posted: a success means
that the workflow took the message, not that somebody can read it.
"""

import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from app.notifications.channels.base import ChannelGoneError
from app.notifications.channels.http import post_webhook
from app.notifications.content import Message

HOSTS = (".api.powerplatform.com", ".logic.azure.com")
# Office 365 connectors, stopped by Microsoft in May 2026.
RETIRED_HOSTS = (".webhook.office.com", "outlook.office.com")
_HOST = re.compile(r"[a-z0-9]([a-z0-9.-]*[a-z0-9])?")
_MARKDOWN = re.compile(r"([\\`*_\[\]()#~|<>])")


class TeamsAddressError(ValueError):
    """The address is refused. The message is a code, translated by the interface."""


def check_teams_webhook(url: str) -> None:
    """Raise ``TeamsAddressError`` unless this is a Workflows webhook."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        raise TeamsAddressError("teams_address") from None
    if host.endswith(RETIRED_HOSTS):
        raise TeamsAddressError("teams_retired")
    if (
        parts.scheme != "https"
        or port not in (None, 443)
        or "@" in parts.netloc
        or "\\" in url
        or parts.fragment
        or not _HOST.fullmatch(host)
        or not host.endswith(HOSTS)
    ):
        raise TeamsAddressError("teams_address")
    # Without a signature, the workflow only answers to people of the tenant.
    if not parse_qs(parts.query).get("sig"):
        raise TeamsAddressError("teams_not_open")


def escape(text: str) -> str:
    """Text blocks read a part of Markdown."""
    return _MARKDOWN.sub(r"\\\1", text)


def _text(text: str, **style: Any) -> dict[str, Any]:
    return {"type": "TextBlock", "text": text, "wrap": True, **style}


def render(message: Message) -> dict[str, Any]:
    body = [
        _text(escape(message.title), weight="Bolder", size="Medium"),
        _text(escape(message.intro)),
        *(_text(escape(fact), spacing="Small") for fact in message.facts),
    ]
    if message.items_title:
        body.append(_text(escape(message.items_title), weight="Bolder"))
    for item in message.items:
        title = escape(item.title)
        body.append(
            _text(f"[{title}]({item.url})" if item.url else title, weight="Bolder", separator=True)
        )
        # A single line break is ignored in Markdown.
        body.append(_text(escape(item.detail).replace("\n", "\n\n"), spacing="None"))
    if message.more:
        body.append(_text(escape(message.more), separator=True))
    card = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.2",
        "body": body,
        "actions": [{"type": "Action.OpenUrl", "title": message.button, "url": message.button_url}],
    }
    return {
        "type": "message",
        "attachments": [
            {
                "contentType": "application/vnd.microsoft.card.adaptive",
                "contentUrl": None,
                "content": card,
            }
        ],
    }


class TeamsChannel:
    async def send(self, address: str, message: Message) -> None:
        try:
            check_teams_webhook(address)
        except TeamsAddressError:
            # ``from None``: nothing about the address may follow.
            raise ChannelGoneError("not a Teams address") from None
        await post_webhook(address, render(message))
