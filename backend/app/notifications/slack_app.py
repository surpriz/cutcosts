"""The CutCosts application in Slack: install it, take its token back.

Only ``incoming-webhook`` is asked for. Slack makes the user choose one channel,
and the token can neither read nor list anything.
https://docs.slack.dev/authentication/installing-with-oauth/
"""

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx
from pydantic import SecretStr

from app.core.config import settings
from app.notifications.channels.http import client
from app.notifications.channels.slack import is_slack_webhook

SCOPE = "incoming-webhook"
AUTHORIZE_URL = "https://slack.com/oauth/v2/authorize"
ACCESS_URL = "https://slack.com/api/oauth.v2.access"
REVOKE_URL = "https://slack.com/api/auth.revoke"
# The token is already useless.
ALREADY_REVOKED = frozenset(
    {"token_revoked", "invalid_auth", "account_inactive", "token_expired", "not_authed"}
)


class SlackError(RuntimeError):
    """Slack refused or did not answer. The message is a code without any secret."""


@dataclass(frozen=True)
class SlackInstall:
    token: SecretStr
    webhook_url: SecretStr
    team_id: str
    team_name: str
    channel_id: str
    channel_name: str


def is_configured() -> bool:
    return bool(settings.SLACK_CLIENT_ID and settings.SLACK_CLIENT_SECRET)


def redirect_uri() -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/settings/slack"


def authorize_url(state: str) -> str:
    query = {
        "client_id": settings.SLACK_CLIENT_ID,
        "scope": SCOPE,
        "redirect_uri": redirect_uri(),
        "state": state,
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


async def _call(url: str, **kwargs: Any) -> dict[str, Any]:
    answer: Any = None
    try:
        async with client() as http:
            answer = (await http.post(url, **kwargs)).json()
    except (httpx.HTTPError, ValueError):
        pass  # Raised below, without the original error: it may quote the answer.
    if not isinstance(answer, dict):
        raise SlackError("slack_unreachable")
    return answer


async def exchange_code(code: str) -> SlackInstall:
    answer = await _call(
        ACCESS_URL,
        data={"code": code, "redirect_uri": redirect_uri()},
        auth=(settings.SLACK_CLIENT_ID, settings.SLACK_CLIENT_SECRET),
    )
    if answer.get("ok") is not True:
        raise SlackError("slack_refused")
    webhook, team = answer.get("incoming_webhook") or {}, answer.get("team") or {}
    token, url = answer.get("access_token"), webhook.get("url")
    team_id, channel_id = team.get("id"), webhook.get("channel_id")
    if not (token and url and team_id and channel_id and is_slack_webhook(url)):
        raise SlackError("slack_refused")
    if answer.get("scope") != SCOPE:
        # More than what we ask for: we do not want to hold such a token.
        raise SlackError("slack_scope")
    return SlackInstall(
        token=SecretStr(token),
        webhook_url=SecretStr(url),
        team_id=str(team_id),
        team_name=str(team.get("name") or ""),
        channel_id=str(channel_id),
        channel_name=str(webhook.get("channel") or channel_id),
    )


async def revoke(token: SecretStr) -> None:
    """Make the token useless. Slack then removes every webhook made with it."""
    answer = await _call(
        REVOKE_URL, headers={"Authorization": f"Bearer {token.get_secret_value()}"}
    )
    if answer.get("revoked") is True or answer.get("error") in ALREADY_REVOKED:
        return
    raise SlackError("slack_refused")
