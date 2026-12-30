"""Calls to Slack and Teams, whose URL or headers hold a secret.

httpx writes every URL to its log at the INFO level, and puts it in the text of
its exceptions: neither may happen here (rule 7.10).
"""

import logging
from typing import Any

import httpx

from app.notifications.channels.base import ChannelGoneError, DeliveryError

TIMEOUT = httpx.Timeout(10.0)
# The address was withdrawn, or an administrator closed the channel.
GONE = frozenset({401, 403, 404, 410})

for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)


def client() -> httpx.AsyncClient:
    # A redirect could lead anywhere, including inside our own network.
    return httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False)


async def post_webhook(url: str, payload: dict[str, Any]) -> None:
    failure: str | None = None
    status = 0
    try:
        async with client() as http:
            status = (await http.post(url, json=payload)).status_code
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        failure = type(exc).__name__
    # Raised out of the ``except`` block: the original error holds the URL.
    if failure is not None:
        raise DeliveryError(f"no answer: {failure}")
    if status in GONE:
        raise ChannelGoneError(f"refused with status {status}")
    if not 200 <= status < 300:
        raise DeliveryError(f"refused with status {status}")
