"""Notifications: recipients, routing rules, outbox

- notification_recipients, notification_rules, notification_deliveries;
- findings.alerted_at: when a critical or high finding was announced. The
  findings already stored count as announced: no flood on the first scan;
- users.pending_email: a new address replaces the old one once confirmed.

Revision ID: 020_notifications
Revises: 019_executive_reports
Create Date: 2026-12-29
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "020_notifications"
down_revision: Union[str, None] = "019_executive_reports"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)


def _id() -> sa.Column:
    return sa.Column("id", UUID, primary_key=True)


def _fk(name: str, target: str, nullable: bool = False) -> sa.Column:
    return sa.Column(name, UUID, sa.ForeignKey(target, ondelete="CASCADE"), nullable=nullable)


def _created_at() -> sa.Column:
    return sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.add_column("users", sa.Column("pending_email", sa.String(255), nullable=True))
    op.add_column("findings", sa.Column("alerted_at", sa.DateTime(), nullable=True))
    op.execute(
        "UPDATE findings SET alerted_at = first_seen_at WHERE severity IN ('critical', 'high')"
    )

    op.create_table(
        "notification_recipients",
        _id(),
        _fk("organization_id", "organizations.id"),
        sa.Column("channel", sa.String(20), nullable=False),
        _fk("user_id", "users.id", nullable=True),
        sa.Column("address", sa.String(320), nullable=True),
        sa.Column("locale", sa.String(10), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("confirmation_sent_at", sa.DateTime(), nullable=True),
        sa.Column("wants_new_findings", sa.Boolean(), nullable=False),
        sa.Column("wants_snooze_expired", sa.Boolean(), nullable=False),
        sa.Column("wants_weekly_digest", sa.Boolean(), nullable=False),
        _created_at(),
        sa.UniqueConstraint(
            "organization_id", "channel", "user_id", name="uq_notification_recipients_user"
        ),
        sa.UniqueConstraint(
            "organization_id", "channel", "address", name="uq_notification_recipients_address"
        ),
        sa.CheckConstraint(
            "(user_id IS NULL) <> (address IS NULL)", name="ck_notification_recipients_one_target"
        ),
    )
    op.create_table(
        "notification_rules",
        _id(),
        _fk("organization_id", "organizations.id"),
        sa.Column("match_value", sa.String(255), nullable=False),
        sa.Column("match_key", sa.String(255), nullable=False),
        _fk("recipient_id", "notification_recipients.id"),
        _created_at(),
        sa.UniqueConstraint(
            "organization_id", "match_key", "recipient_id", name="uq_notification_rules_match"
        ),
    )
    op.create_table(
        "notification_deliveries",
        _id(),
        _fk("organization_id", "organizations.id"),
        _fk("recipient_id", "notification_recipients.id"),
        sa.Column("event_type", sa.String(30), nullable=False),
        sa.Column("dedup_key", sa.String(255), nullable=False, unique=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        _created_at(),
    )
    for table, column in (
        ("notification_recipients", "organization_id"),
        ("notification_recipients", "user_id"),
        ("notification_rules", "organization_id"),
        ("notification_rules", "recipient_id"),
        ("notification_deliveries", "organization_id"),
        ("notification_deliveries", "recipient_id"),
    ):
        op.create_index(f"ix_{table}_{column}", table, [column])
    op.create_index(
        "ix_notification_deliveries_due", "notification_deliveries", ["status", "next_attempt_at"]
    )


def downgrade() -> None:
    op.drop_table("notification_deliveries")
    op.drop_table("notification_rules")
    op.drop_table("notification_recipients")
    op.drop_column("findings", "alerted_at")
    op.drop_column("users", "pending_email")
