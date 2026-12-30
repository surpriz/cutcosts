"""What leaves for Slack and Teams, and where it may go."""

import json
import logging
from collections.abc import Callable

import httpx
import pytest

from app.core.error_tracking import error_tracking_options
from app.notifications.channels import http, slack, teams
from app.notifications.channels.base import ChannelGoneError, DeliveryError
from app.notifications.content import Message, MessageItem, masked

SLACK_URL = "https://hooks.slack.com/services/T0/B0/verysecretvalue"
TEAMS_URL = (
    "https://default1.02.environment.api.powerplatform.com:443/powerautomate/automations/direct/"
    "workflows/abc/triggers/manual/paths/invoke?api-version=1&sig=verysecretvalue"
)
MESSAGE = Message(
    locale="en",
    subject="1 new finding",
    title="1 new <finding>",
    intro="Found & sorted",
    button="Open in CutCosts",
    button_url="https://cutcosts.tech/dashboard/findings",
    items=(
        MessageItem(
            "Critical · Public bucket", "Why.\n<!channel> *x*", "https://cutcosts.tech/f?a=1&b=2"
        ),
    ),
)


@pytest.fixture
def answer(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[httpx.Request]]:
    """Slack and Teams as they answer, without the network."""

    def use(status: int = 200, error: Exception | None = None) -> list[httpx.Request]:
        seen: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if error is not None:
                raise error
            return httpx.Response(status, headers={"Location": "http://169.254.169.254/"})

        monkeypatch.setattr(
            http,
            "client",
            lambda: httpx.AsyncClient(
                transport=httpx.MockTransport(handle), follow_redirects=False
            ),
        )
        return seen

    return use


def test_slack_text_cannot_mention_or_link() -> None:
    payload = slack.render(MESSAGE)
    text = json.dumps(payload, ensure_ascii=False)

    assert "<!channel>" not in text
    assert "&lt;!channel&gt;" in text
    assert "<https://cutcosts.tech/f?a=1&amp;b=2|Critical · Public bucket>" in text
    assert payload["text"] == "1 new &lt;finding&gt;"
    assert payload["unfurl_links"] is False


def test_teams_card_escapes_markdown() -> None:
    payload = teams.render(MESSAGE)
    (attachment,) = payload["attachments"]
    texts = [block["text"] for block in attachment["content"]["body"]]

    assert payload["type"] == "message"
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert texts[2] == "[Critical · Public bucket](https://cutcosts.tech/f?a=1&b=2)"
    assert texts[3] == "Why.\n\n\\<!channel\\> \\*x\\*"


def test_a_masked_identifier_keeps_its_end_only() -> None:
    assert masked("arn:aws:s3:::acme-payroll-4f2a") == "…4f2a"
    assert masked("short") == "…"
    assert masked("bucket-<b>*]x") == "…t-bx"


@pytest.mark.parametrize(
    "url",
    [TEAMS_URL, "https://prod-1.westeurope.logic.azure.com:443/workflows/a?sig=b"],
)
def test_workflow_addresses_are_accepted(url: str) -> None:
    teams.check_teams_webhook(url)


@pytest.mark.parametrize(
    ("url", "code"),
    [
        ("http://prod.logic.azure.com/w?sig=a", "teams_address"),
        ("https://169.254.169.254/w?sig=a", "teams_address"),
        ("https://localhost/w?sig=a", "teams_address"),
        ("https://logic.azure.com.evil.example/w?sig=a", "teams_address"),
        ("https://evillogic.azure.com/w?sig=a", "teams_address"),
        ("https://x.logic.azure.com@evil.example/w?sig=a", "teams_address"),
        ("https://evil.example\\.logic.azure.com/w?sig=a", "teams_address"),
        ("https://evil.example#.logic.azure.com/w?sig=a", "teams_address"),
        ("https://x.logic.azure.com:8080/w?sig=a", "teams_address"),
        ("https://x.logic.azure.com:port/w?sig=a", "teams_address"),
        ("https://acme.webhook.office.com/webhookb2/a", "teams_retired"),
        ("https://x.logic.azure.com/w?api-version=1", "teams_not_open"),
    ],
)
def test_other_addresses_are_refused(url: str, code: str) -> None:
    with pytest.raises(teams.TeamsAddressError, match=f"^{code}$"):
        teams.check_teams_webhook(url)


@pytest.mark.parametrize(
    ("channel", "url"), [(slack.SlackChannel(), SLACK_URL), (teams.TeamsChannel(), TEAMS_URL)]
)
class TestSending:
    @pytest.mark.parametrize("status", [200, 202])
    async def test_accepted(self, answer, channel, url, status) -> None:  # type: ignore[no-untyped-def]
        seen = answer(status)
        await channel.send(url, MESSAGE)
        assert [str(request.url.host) for request in seen] == [httpx.URL(url).host]

    @pytest.mark.parametrize("status", [401, 403, 404, 410])
    async def test_withdrawn(self, answer, channel, url, status) -> None:  # type: ignore[no-untyped-def]
        answer(status)
        with pytest.raises(ChannelGoneError):
            await channel.send(url, MESSAGE)

    @pytest.mark.parametrize("status", [302, 400, 429, 500])
    async def test_tried_again_later(self, answer, channel, url, status) -> None:  # type: ignore[no-untyped-def]
        """A redirect is an error: it is not followed."""
        seen = answer(status)
        with pytest.raises(DeliveryError) as caught:
            await channel.send(url, MESSAGE)
        assert not isinstance(caught.value, ChannelGoneError)
        assert len(seen) == 1

    async def test_the_address_is_never_written_down(  # type: ignore[no-untyped-def]
        self, answer, channel, url, caplog
    ) -> None:
        caplog.set_level(logging.DEBUG)
        answer(200)
        await channel.send(url, MESSAGE)
        answer(error=httpx.ConnectError(f"cannot reach {url}"))
        with pytest.raises(DeliveryError) as caught:
            await channel.send(url, MESSAGE)

        error = caught.value
        assert (error.__cause__, error.__context__) == (None, None)
        assert "verysecretvalue" not in caplog.text + str(error)


@pytest.mark.parametrize("channel", [slack.SlackChannel(), teams.TeamsChannel()])
async def test_a_foreign_address_is_never_called(answer, channel) -> None:  # type: ignore[no-untyped-def]
    seen = answer(200)
    with pytest.raises(ChannelGoneError):
        await channel.send("https://evil.example/services/x?sig=1", MESSAGE)
    assert seen == []


def test_error_reports_do_not_record_outgoing_calls() -> None:
    from sentry_sdk.integrations.httpx import HttpxIntegration

    disabled = error_tracking_options()["disabled_integrations"]
    assert any(isinstance(integration, HttpxIntegration) for integration in disabled)
