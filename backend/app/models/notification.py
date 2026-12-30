"""Notifications: who may receive them, how they are routed, what is to be sent.

One set of tables for every channel: email, Slack and Teams. A channel has a
value in ``channel`` and a sender in ``app/notifications/channels``.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.core.database import Base


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


def _organization_fk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


class ChatChannel(Base):
    """A Slack or Teams channel connected by an organization.

    Its webhook address is a secret: it lives in the token vault, under the id
    of this row, never here.
    """

    __tablename__ = "chat_channels"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "service",
            "workspace_id",
            "external_id",
            name="uq_chat_channels_external",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    service: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # Given by Slack. Teams tells nothing about the channel behind an address.
    workspace_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    workspace_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    external_id: Mapped[str | None] = mapped_column(String(50), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class NotificationRecipient(Base):
    """Someone an organization may notify, with their preferences.

    Either a member (``user_id``: the address is always the one of the user), a
    chat channel (``channel_id``), or an outside address (``address``) that
    receives nothing until its holder confirmed it. An address read in a tag
    never creates a row here.
    """

    __tablename__ = "notification_recipients"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "channel", "user_id", name="uq_notification_recipients_user"
        ),
        UniqueConstraint(
            "organization_id", "channel", "address", name="uq_notification_recipients_address"
        ),
        UniqueConstraint("channel_id", name="uq_notification_recipients_channel"),
        CheckConstraint(
            "(CASE WHEN user_id IS NULL THEN 0 ELSE 1 END)"
            " + (CASE WHEN address IS NULL THEN 0 ELSE 1 END)"
            " + (CASE WHEN channel_id IS NULL THEN 0 ELSE 1 END) = 1",
            name="ck_notification_recipients_one_target",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    address: Mapped[str | None] = mapped_column(String(320), nullable=True)
    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=True
    )
    locale: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    confirmation_sent_at: Mapped[datetime | None] = mapped_column(nullable=True)
    wants_new_findings: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    wants_snooze_expired: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    wants_weekly_digest: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class NotificationRule(Base):
    """Findings whose owner is ``match_value`` go to this recipient."""

    __tablename__ = "notification_rules"
    __table_args__ = (
        UniqueConstraint(
            "organization_id", "match_key", "recipient_id", name="uq_notification_rules_match"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    match_value: Mapped[str] = mapped_column(String(255), nullable=False)  # as typed
    match_key: Mapped[str] = mapped_column(String(255), nullable=False)  # as compared
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notification_recipients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class NotificationDelivery(Base):
    """One message to send to one recipient (outbox).

    Written in the transaction of the event and sent later, so an event is
    never lost and a mail server down never breaks a scan. ``payload`` holds
    ids only: the text is built when the message leaves.
    """

    __tablename__ = "notification_deliveries"
    __table_args__ = (Index("ix_notification_deliveries_due", "status", "next_attempt_at"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    recipient_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notification_recipients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    dedup_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime] = mapped_column(nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
