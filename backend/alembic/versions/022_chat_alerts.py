"""Slack and Teams alerts (V1-04)

- subscription_plans.has_chat_alerts: the capability, false on every plan. The
  Growth plan will carry it when it exists;
- service_tokens.slot: several secrets for one service (one per channel);
- chat_channels: the channels an organization connected. No secret there;
- notification_recipients.channel_id: a channel receives alerts like a person.

Downgrading forgets every connected channel and erases its secrets.

Revision ID: 022_chat_alerts
Revises: 021_service_token_vault
Create Date: 2026-12-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "022_chat_alerts"
down_revision: Union[str, None] = "021_service_token_vault"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
ONE_TARGET = "ck_notification_recipients_one_target"


def upgrade() -> None:
    op.add_column(
        "subscription_plans",
        sa.Column("has_chat_alerts", sa.Boolean(), nullable=False, server_default=sa.false()),
    )

    op.add_column(
        "service_tokens",
        sa.Column("slot", sa.String(100), nullable=False, server_default=""),
    )
    op.drop_constraint("uq_service_tokens_service", "service_tokens", type_="unique")
    op.create_unique_constraint(
        "uq_service_tokens_slot", "service_tokens", ["organization_id", "service", "slot"]
    )

    op.create_table(
        "chat_channels",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "organization_id",
            UUID,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("service", sa.String(20), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("workspace_id", sa.String(50), nullable=True),
        sa.Column("workspace_name", sa.String(100), nullable=True),
        sa.Column("external_id", sa.String(50), nullable=True),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column(
            "created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint(
            "organization_id",
            "service",
            "workspace_id",
            "external_id",
            name="uq_chat_channels_external",
        ),
    )
    op.create_index("ix_chat_channels_organization_id", "chat_channels", ["organization_id"])

    op.add_column(
        "notification_recipients",
        sa.Column(
            "channel_id",
            UUID,
            sa.ForeignKey("chat_channels.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_unique_constraint(
        "uq_notification_recipients_channel", "notification_recipients", ["channel_id"]
    )
    op.drop_constraint(ONE_TARGET, "notification_recipients", type_="check")
    op.create_check_constraint(
        ONE_TARGET,
        "notification_recipients",
        "(CASE WHEN user_id IS NULL THEN 0 ELSE 1 END)"
        " + (CASE WHEN address IS NULL THEN 0 ELSE 1 END)"
        " + (CASE WHEN channel_id IS NULL THEN 0 ELSE 1 END) = 1",
    )


def downgrade() -> None:
    # Their rules and messages follow (ON DELETE CASCADE).
    op.execute("DELETE FROM notification_recipients WHERE channel_id IS NOT NULL")
    op.drop_constraint(ONE_TARGET, "notification_recipients", type_="check")
    op.create_check_constraint(
        ONE_TARGET, "notification_recipients", "(user_id IS NULL) <> (address IS NULL)"
    )
    op.drop_constraint(
        "uq_notification_recipients_channel", "notification_recipients", type_="unique"
    )
    op.drop_column("notification_recipients", "channel_id")
    op.drop_table("chat_channels")

    op.execute("DELETE FROM service_tokens WHERE slot <> ''")
    op.drop_constraint("uq_service_tokens_slot", "service_tokens", type_="unique")
    op.create_unique_constraint(
        "uq_service_tokens_service", "service_tokens", ["organization_id", "service"]
    )
    op.drop_column("service_tokens", "slot")
    op.drop_column("subscription_plans", "has_chat_alerts")
