"""Texts, escaping, signed links."""

import email
import uuid
from datetime import timedelta
from decimal import Decimal
from string import Formatter
from unittest.mock import MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import FindingDraft, ResourceRef, persist_drafts
from app.core.security import decode_token
from app.domain.money import Money
from app.notifications.channels.email import EmailChannel, render_html, render_text
from app.notifications.events import EventType
from app.notifications.outbox import deliver_due
from app.notifications.routing import member_recipient
from app.notifications.texts import TEXTS, Words
from app.notifications.tokens import (
    CONFIRMATION_VALID_FOR,
    InvalidLinkError,
    confirmation_token,
    read_confirmation_token,
    read_unsubscribe_token,
    unsubscribe_token,
)
from app.notifications.triggers import announce_new_findings
from app.services import email_service
from tests.factories import FX, PUBLIC_BUCKET, add_controls, guidance
from tests.notifications.helpers import NOW, FakeChannel, paid_tenant


def test_both_languages_say_the_same_things() -> None:
    def fields(text: str) -> set[str]:
        return {name for _, name, _, _ in Formatter().parse(text) if name}

    assert TEXTS["en"].keys() == TEXTS["fr"].keys()
    for key, text in TEXTS["en"].items():
        assert fields(text) == fields(TEXTS["fr"][key]), key
        assert TEXTS["fr"][key].strip()


@pytest.mark.parametrize(
    ("locale", "amount", "currency", "expected"),
    [
        ("en", "1234.5", "EUR", "€1,234.50"),
        ("en", "1234", "USD", "$1,234"),
        ("en", "12", "CHF", "CHF\u00a012"),
        ("fr", "1234.5", "EUR", "1\u202f234,50\u00a0€"),
        ("fr", "12", "CHF", "12\u00a0CHF"),
    ],
)
def test_money(locale: str, amount: str, currency: str, expected: str) -> None:
    assert Words(locale).money(Money(Decimal(amount), currency)) == expected


async def test_names_from_the_cloud_are_shown_never_run(db_session: AsyncSession) -> None:
    tenant = await paid_tenant(db_session, "owner@example.com")
    recipient = await member_recipient(db_session, tenant.organization, tenant.user.id)
    recipient.locale = "fr"
    await add_controls(db_session, PUBLIC_BUCKET)
    draft = FindingDraft(
        resource=ResourceRef(
            resource_id="b",
            resource_type="s3_bucket",
            region="eu-west-3",
            name='<img src=x onerror="alert(1)">\r\nBcc: victim@example.com' + "x" * 300,
        ),
        monthly_cost=Money(Decimal("3"), "USD"),
        monthly_saving=Money(Decimal("0"), "USD"),
        evidence={"public": True},
        fix_guidance=guidance("b"),
    )
    await persist_drafts(db_session, tenant.context(), PUBLIC_BUCKET, [draft], FX)
    await announce_new_findings(db_session, tenant.account, NOW)
    channel = FakeChannel()
    await deliver_due(db_session, NOW, channels={"email": channel})

    [(_, message)] = channel.sent
    html = render_html(message)
    assert "<img" not in html and "&lt;img" in html
    assert "Bcc" not in message.subject
    assert "\n" not in message.items[0].detail and "\r" not in message.items[0].detail
    assert len(message.items[0].detail) < 200
    assert "Bucket S3 public" in html and 'lang="fr"' in html
    assert message.unsubscribe_url and message.unsubscribe_url in render_text(message)


async def test_the_email_can_be_stopped_from_the_mail_client(
    monkeypatch: pytest.MonkeyPatch, db_session: AsyncSession
) -> None:
    tenant = await paid_tenant(db_session, "owner@example.com")
    from tests.notifications.helpers import found

    await found(db_session, tenant, "")
    await announce_new_findings(db_session, tenant.account, NOW)
    smtp = MagicMock()
    monkeypatch.setattr(email_service.smtplib, "SMTP", smtp)
    monkeypatch.setattr(email_service.settings, "SMTP_HOST", "smtp.test")
    monkeypatch.setattr(email_service.settings, "SMTP_PORT", 587)
    monkeypatch.setattr(email_service.settings, "EMAILS_FROM_EMAIL", "noreply@cutcosts.tech")

    counts = await deliver_due(db_session, NOW, channels={"email": EmailChannel()})

    assert counts["sent"] == 1
    _, to, raw = smtp.return_value.__enter__.return_value.sendmail.call_args.args
    parsed = email.message_from_string(raw)
    assert to == parsed["To"] == "owner@example.com"
    assert parsed["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"
    assert "/api/v1/notifications/unsubscribe/one-click?token=" in parsed["List-Unsubscribe"]


class TestLinks:
    ID = uuid.uuid4()

    def test_round_trip(self) -> None:
        assert read_confirmation_token(confirmation_token(self.ID, NOW), NOW) == self.ID
        token = unsubscribe_token(self.ID, EventType.WEEKLY_DIGEST)
        assert read_unsubscribe_token(token) == (self.ID, EventType.WEEKLY_DIGEST)

    def test_a_confirmation_expires(self) -> None:
        token = confirmation_token(self.ID, NOW)
        with pytest.raises(InvalidLinkError):
            read_confirmation_token(token, NOW + CONFIRMATION_VALID_FOR + timedelta(seconds=1))

    def test_a_link_does_one_thing_for_one_person(self) -> None:
        stop = unsubscribe_token(self.ID, EventType.WEEKLY_DIGEST)
        recipient, event, signature = stop.split(".")
        for forged in (
            f"{uuid.uuid4().hex}.{event}.{signature}",
            f"{recipient}.new_findings.{signature}",
            f"{recipient}.{event}.",
            f"{recipient}.{event}.é",
            "",
            "a.b",
        ):
            with pytest.raises(InvalidLinkError):
                read_unsubscribe_token(forged)
        with pytest.raises(InvalidLinkError):
            read_confirmation_token(stop, NOW)
        assert decode_token(stop) is None
