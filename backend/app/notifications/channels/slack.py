"""Slack channel: an incoming webhook, which can post in one channel and read nothing.

https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/
"""

from typing import Any
from urllib.parse import urlsplit

from app.notifications.channels.base import ChannelGoneError
from app.notifications.channels.http import post_webhook
from app.notifications.content import Message

MAX_HEADER = 150


def is_slack_webhook(url: str) -> bool:
    return url.startswith("https://hooks.slack.com/services/") and urlsplit(url).query == ""


def escape(text: str) -> str:
    """The three characters Slack reads as a mention or a link."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _link(url: str, label: str) -> str:
    return f"<{escape(url)}|{escape(label)}>"


def _section(text: str) -> dict[str, Any]:
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def render(message: Message) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = [
        {
            "type": "header",
            "text": {"type": "plain_text", "text": message.title[:MAX_HEADER], "emoji": False},
        },
        _section(escape(message.intro)),
    ]
    if message.facts:
        blocks.append(_section("\n".join(escape(fact) for fact in message.facts)))
    if message.items_title:
        blocks.append(_section(f"*{escape(message.items_title)}*"))
    for item in message.items:
        title = _link(item.url, item.title) if item.url else escape(item.title)
        blocks.append(_section(f"*{title}*\n{escape(item.detail)}"))
    if message.more:
        blocks.append(_section(escape(message.more)))
    blocks.append(_section(_link(message.button_url, message.button)))
    return {
        # Read by the phone notification and by screen readers.
        "text": escape(message.title),
        "blocks": blocks,
        "unfurl_links": False,
        "unfurl_media": False,
    }


class SlackChannel:
    async def send(self, address: str, message: Message) -> None:
        if not is_slack_webhook(address):
            raise ChannelGoneError("not a Slack address")
        await post_webhook(address, render(message))
