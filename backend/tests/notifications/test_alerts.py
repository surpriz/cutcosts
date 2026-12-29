"""Alerts from the event to the message (V1-04): routing, grouping, plan, retries."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine import persist_drafts
from app.domain.enums import FindingStatus, MemberRole
from app.domain.findings_service import change_status, resolve_missing
from app.models.finding import Finding
from app.models.notification import NotificationRecipient, NotificationRule
from app.models.organization import Member
from app.models.user_subscription import UserSubscription
from app.notifications import triggers
from app.notifications.events import EventType
from app.notifications.outbox import KEEP_FOR, MAX_ATTEMPTS, RETRY_AFTER, deliver_due, purge_old
from app.notifications.recipients import add_rule, confirm_address, unsubscribe
from app.notifications.routing import Router, member_recipient
from app.notifications.tokens import confirmation_token, unsubscribe_token
from app.notifications.triggers import (
    announce_new_findings,
    announce_new_findings_safely,
    enqueue_weekly_digests,
)
from app.workers.tasks import wake_expired_snoozes_and_audit
from tests.factories import FX, IDLE_VOLUME, PUBLIC_BUCKET, Tenant, add_controls, volume_draft
from tests.notifications.helpers import (
    NOW,
    FakeChannel,
    add_member,
    deliveries,
    demo_tenant,
    found,
    paid_tenant,
)

OWNER = "owner@example.com"


@pytest.fixture
async def tenant(db_session: AsyncSession) -> Tenant:
    return await paid_tenant(db_session, OWNER)


async def send(db: AsyncSession, now: datetime = NOW) -> FakeChannel:
    channel = FakeChannel()
    await deliver_due(db, now, channels={"email": channel})
    return channel


async def rule(db: AsyncSession, tenant: Tenant, match: str, address: str) -> NotificationRecipient:
    _, recipient, _ = await add_rule(
        db,
        tenant.organization,
        tenant.user,
        match=match,
        address=address,
        locale="en",
        now=NOW,
    )
    await db.commit()
    return recipient


async def confirmed_rule(
    db: AsyncSession, tenant: Tenant, match: str, address: str
) -> NotificationRecipient:
    recipient = await rule(db, tenant, match, address)
    await confirm_address(db, confirmation_token(recipient.id, NOW), NOW)
    await db.commit()
    await send(db)  # the question, dropped: already answered
    return recipient


class TestRouting:
    async def test_a_tag_never_makes_an_address(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        """Rule 7.11: a tag is data. The organization owner gets the alert instead."""
        await found(db_session, tenant, "attacker@evil.example", f"{OWNER}, attacker@evil.example")
        await announce_new_findings(db_session, tenant.account, NOW)
        await enqueue_weekly_digests(db_session, NOW)

        channel = await send(db_session)

        assert channel.addresses == [OWNER, OWNER]
        assert (
            await db_session.execute(select(NotificationRecipient.address))
        ).scalars().all() == [None]

    async def test_the_member_named_by_the_owner_gets_the_alert(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await add_member(db_session, tenant, "Dev@Example.com")
        await found(db_session, tenant, " dev@example.COM ")
        await announce_new_findings(db_session, tenant.account, NOW)

        assert (await send(db_session)).addresses == ["Dev@Example.com"]

    @pytest.mark.parametrize("field", ["email_verified", "is_active"])
    async def test_a_member_without_a_proven_address_gets_nothing(
        self, db_session: AsyncSession, tenant: Tenant, field: str
    ) -> None:
        member = await add_member(db_session, tenant, "dev@example.com")
        setattr(member, field, False)
        await db_session.commit()
        await found(db_session, tenant, "dev@example.com")
        await announce_new_findings(db_session, tenant.account, NOW)

        assert (await send(db_session)).addresses == [OWNER]

    async def test_a_rule_waits_for_the_address_to_agree(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        recipient = await rule(db_session, tenant, "Team Payments", "pay@partner.example")
        await found(db_session, tenant, "team  payments")
        await announce_new_findings(db_session, tenant.account, NOW)

        before = await send(db_session)

        assert before.addresses == [OWNER, "pay@partner.example"]
        question = next(m for a, m in before.sent if a == "pay@partner.example")
        assert question.title == "Confirm your address"
        assert OWNER in question.intro
        assert question.items == ()

        await confirm_address(db_session, confirmation_token(recipient.id, NOW), NOW)
        await found(db_session, tenant, "TEAM PAYMENTS", start=10)
        await announce_new_findings(db_session, tenant.account, NOW)

        assert (await send(db_session)).addresses == ["pay@partner.example"]

    async def test_a_rule_to_a_member_works_at_once(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await add_member(db_session, tenant, "dev@example.com")
        await rule(db_session, tenant, "platform", "DEV@example.com")
        await found(db_session, tenant, "platform")
        await announce_new_findings(db_session, tenant.account, NOW)

        assert (await send(db_session)).addresses == ["dev@example.com"]

    async def test_who_opted_out_leaves_the_alert_to_the_owner(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        member = await add_member(db_session, tenant, "dev@example.com")
        recipient = await member_recipient(db_session, tenant.organization, member.id)
        await unsubscribe(db_session, unsubscribe_token(recipient.id, EventType.NEW_FINDINGS))
        await found(db_session, tenant, "dev@example.com")
        await announce_new_findings(db_session, tenant.account, NOW)

        assert (await send(db_session)).addresses == [OWNER]

    async def test_rules_stay_inside_their_organization(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        other = await paid_tenant(db_session, "other@example.com")
        recipient = await confirmed_rule(db_session, other, "payments", "pay@partner.example")
        # Even the email address of somebody else's member reaches nobody else.
        await found(db_session, tenant, "payments", "other@example.com")
        await announce_new_findings(db_session, tenant.account, NOW)

        assert (await send(db_session)).addresses == [OWNER]
        router = await Router.load(db_session, tenant.organization)
        assert router.address_of(recipient) is None


class TestNewFindings:
    async def test_one_email_per_recipient_for_a_whole_scan(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await add_member(db_session, tenant, "dev@example.com")
        await found(db_session, tenant, *[""] * 12, *["dev@example.com"] * 2)

        alerted = await announce_new_findings_safely(db_session, tenant.account)
        channel = await send(db_session, datetime.max - timedelta(days=1))

        assert len(alerted) == 2
        assert channel.addresses == ["dev@example.com", OWNER]
        messages = dict(channel.sent)
        assert "12 new" in messages[OWNER].subject
        assert len(messages[OWNER].items) == 10
        assert messages[OWNER].more == "And 2 more in CutCosts."
        # Most urgent first: the biggest saving at equal severity.
        assert "bucket-11" in messages[OWNER].items[0].detail
        assert len(messages["dev@example.com"].items) == 2

    async def test_a_finding_is_announced_once_until_it_comes_back(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        [finding] = await found(db_session, tenant, "")
        await announce_new_findings(db_session, tenant.account, NOW)
        await found(db_session, tenant, "")
        await announce_new_findings(db_session, tenant.account, NOW)
        assert len(await deliveries(db_session)) == 1

        await resolve_missing(
            db_session,
            organization_id=tenant.organization.id,
            cloud_account_id=tenant.account.id,
            seen_dedup_keys=[],
            control_ids=["AWS-01"],
            scan_complete=True,
        )
        assert finding.status == "resolved"
        await found(db_session, tenant, "")
        await announce_new_findings(db_session, tenant.account, NOW)

        assert len(await deliveries(db_session)) == 2

    async def test_low_severity_is_not_urgent(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await add_controls(db_session, IDLE_VOLUME)
        await persist_drafts(db_session, tenant.context(), IDLE_VOLUME, [volume_draft()], FX)
        await announce_new_findings(db_session, tenant.account, NOW)

        assert await deliveries(db_session) == []

    async def test_a_finding_handled_before_the_email_leaves_is_not_announced(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        first, second = await found(db_session, tenant, "", "")
        await announce_new_findings(db_session, tenant.account, NOW)
        await change_status(db_session, first, FindingStatus.ACKNOWLEDGED)
        channel = await send(db_session)
        assert "1 new flaw" in channel.sent[0][1].subject

        await found(db_session, tenant, "", start=5)
        await announce_new_findings(db_session, tenant.account, NOW)
        for finding in (await db_session.execute(select(Finding))).scalars():
            finding.status = FindingStatus.ACKNOWLEDGED.value
        await db_session.commit()

        assert (await send(db_session)).sent == []
        assert {d.status for d in await deliveries(db_session)} == {"sent", "skipped"}

    async def test_a_failure_never_breaks_the_scan_and_is_caught_up(
        self, db_session: AsyncSession, tenant: Tenant, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        [finding] = await found(db_session, tenant, "")

        async def broken(*_: object) -> None:
            raise RuntimeError("boom")

        with monkeypatch.context() as patch:
            patch.setattr(triggers, "_enqueue_grouped", broken)
            assert await announce_new_findings_safely(db_session, tenant.account) == set()
        await db_session.refresh(finding)
        assert finding.alerted_at is None

        assert await announce_new_findings_safely(db_session, tenant.account) == {tenant.user.id}


class TestSnooze:
    async def test_the_end_of_a_snooze_is_announced_once(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await add_controls(db_session, IDLE_VOLUME)
        findings = await persist_drafts(
            db_session,
            tenant.context(),
            IDLE_VOLUME,
            [volume_draft("vol-1"), volume_draft("vol-2")],
            FX,
        )
        for finding in findings:
            finding.status = FindingStatus.SNOOZED.value
            finding.snoozed_until = datetime(2026, 1, 1)
        await db_session.commit()

        assert await wake_expired_snoozes_and_audit(db_session) == {"woken": 2}
        assert await wake_expired_snoozes_and_audit(db_session) == {"woken": 0}
        channel = await send(db_session, datetime.max - timedelta(days=1))

        [(address, message)] = channel.sent
        assert address == OWNER
        assert message.title == "2 snoozed findings are back"


class TestWeekly:
    async def test_owners_get_everything_and_the_others_their_own(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await add_member(db_session, tenant, "dev@example.com")
        await add_member(db_session, tenant, "idle@example.com", MemberRole.ADMIN)
        await found(db_session, tenant, "", "", "dev@example.com")

        assert await enqueue_weekly_digests(db_session, NOW) == 2
        assert await enqueue_weekly_digests(db_session, NOW + timedelta(hours=1)) == 0
        messages = dict((await send(db_session)).sent)

        assert set(messages) == {OWNER, "dev@example.com"}
        assert "Still to handle: 3, including 3 critical or high" in messages[OWNER].facts
        assert (
            "Still to handle: 1, including 1 critical or high" in messages["dev@example.com"].facts
        )
        assert len(messages["dev@example.com"].items) == 1
        # No exchange rate known: no total rather than a wrong one.
        assert not any("savings" in fact for fact in messages[OWNER].facts)

        assert await enqueue_weekly_digests(db_session, NOW + timedelta(days=7)) == 2

    async def test_nothing_to_say_nothing_sent(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await enqueue_weekly_digests(db_session, NOW)

        assert (await send(db_session)).sent == []

    async def test_old_messages_are_forgotten(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await enqueue_weekly_digests(db_session, NOW)
        await purge_old(db_session, NOW + KEEP_FOR)
        assert len(await deliveries(db_session)) == 1
        await purge_old(db_session, NOW + KEEP_FOR + timedelta(days=1))
        assert await deliveries(db_session) == []


class TestPlan:
    async def test_a_free_organization_gets_no_alert(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        subscription = (await db_session.execute(select(UserSubscription))).scalar_one()
        subscription.status = "canceled"
        [finding] = await found(db_session, tenant, "")

        assert await announce_new_findings(db_session, tenant.account, NOW) == set()
        assert await enqueue_weekly_digests(db_session, NOW) == 0
        assert await deliveries(db_session) == []

        # Paying later does not announce the past as new.
        subscription.status = "active"
        await db_session.commit()
        await db_session.refresh(finding)
        assert finding.alerted_at == NOW
        assert await announce_new_findings(db_session, tenant.account, NOW) == set()

    async def test_the_plan_is_checked_again_when_sending(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await found(db_session, tenant, "")
        await announce_new_findings(db_session, tenant.account, NOW)
        (await db_session.execute(select(UserSubscription))).scalar_one().status = "canceled"
        await db_session.commit()

        assert (await send(db_session)).sent == []

    async def test_a_demo_organization_gets_no_alert(self, db_session: AsyncSession) -> None:
        demo = await demo_tenant(db_session)

        assert await announce_new_findings(db_session, demo.account, NOW) == set()
        assert await enqueue_weekly_digests(db_session, NOW) == 0


class TestSending:
    async def test_retries_then_gives_up(self, db_session: AsyncSession, tenant: Tenant) -> None:
        await found(db_session, tenant, "")
        await announce_new_findings(db_session, tenant.account, NOW)
        await db_session.commit()
        broken, now = {"email": FakeChannel(broken=True)}, NOW

        assert await deliver_due(db_session, now, channels=broken) == {
            "sent": 0,
            "skipped": 0,
            "retried": 1,
            "failed": 0,
        }
        # Not due yet.
        assert (await deliver_due(db_session, now, channels=broken))["retried"] == 0
        for wait in RETRY_AFTER:
            now += wait
            counts = await deliver_due(db_session, now, channels=broken)
        assert counts["failed"] == 1
        [delivery] = await deliveries(db_session)
        assert (delivery.status, delivery.attempts) == ("failed", MAX_ATTEMPTS)

    async def test_one_bad_message_does_not_stop_the_others(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        await found(db_session, tenant, "")
        await announce_new_findings(db_session, tenant.account, NOW)
        [bad] = await deliveries(db_session)
        bad.payload = {"finding_ids": ["not-an-id"]}
        bad.next_attempt_at = NOW - timedelta(minutes=1)
        await enqueue_weekly_digests(db_session, NOW)

        channel = await send(db_session)

        assert [m.title for _, m in channel.sent] == ["Your cloud this week"]

    async def test_who_left_or_unsubscribed_meanwhile_gets_nothing(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        member = await add_member(db_session, tenant, "dev@example.com")
        recipient = await confirmed_rule(db_session, tenant, "payments", "pay@partner.example")
        await found(db_session, tenant, "dev@example.com", "payments")
        await announce_new_findings(db_session, tenant.account, NOW)
        membership = await db_session.execute(select(Member).where(Member.user_id == member.id))
        await db_session.delete(membership.scalar_one())
        await unsubscribe(
            db_session, unsubscribe_token(recipient.id, EventType.WEEKLY_DIGEST), everything=True
        )
        await db_session.commit()

        assert (await send(db_session)).sent == []

    async def test_a_deleted_rule_takes_its_address_and_messages_away(
        self, db_session: AsyncSession, tenant: Tenant
    ) -> None:
        from app.notifications.recipients import remove_rule

        recipient = await confirmed_rule(db_session, tenant, "payments", "pay@partner.example")
        [stored] = (await db_session.execute(select(NotificationRule))).scalars().all()
        await remove_rule(db_session, tenant.organization, tenant.user, stored)

        assert await db_session.get(NotificationRecipient, recipient.id) is None


async def test_a_severity_that_rises_is_announced(db_session: AsyncSession, tenant: Tenant) -> None:
    from app.domain.enums import Severity

    await add_controls(db_session, PUBLIC_BUCKET)
    for severity, expected in ((Severity.MEDIUM, 0), (Severity.HIGH, 1)):
        await persist_drafts(
            db_session,
            tenant.context(),
            PUBLIC_BUCKET,
            [replace(volume_draft(), severity=severity)],
            FX,
        )
        await announce_new_findings(db_session, tenant.account, NOW)
        assert len(await deliveries(db_session)) == expected
