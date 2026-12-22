"""Pricing grid of December 2026: Free + Starter (149 EUR)

Revision ID: 012_starter_pricing_grid
Revises: 011_aws_role_connection
Create Date: 2026-12-22

- adds the Starter plan (149.00 EUR excl. VAT a month);
- Pro (29 EUR) and Enterprise (99 EUR) stop being sold: is_active = false.
  They are not deleted, so any subscription still pointing at them keeps
  working, and the downgrade can bring them back.

Growth (449 EUR) and Business come with V1 and V2, not here.
The Stripe Price ID is not stored here: it comes from STRIPE_PRICE_ID_STARTER.
"""

import uuid
from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "012_starter_pricing_grid"
down_revision: Union[str, None] = "011_aws_role_connection"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RETIRED_PLANS = ("pro", "enterprise")


def upgrade() -> None:
    bind = op.get_bind()
    exists = bind.execute(
        sa.text("SELECT count(*) FROM subscription_plans WHERE name = 'starter'")
    ).scalar()

    if exists:
        bind.execute(
            sa.text(
                "UPDATE subscription_plans SET price_monthly = 149.00, currency = 'EUR', "
                "is_active = true WHERE name = 'starter'"
            )
        )
    else:
        # Same limits and options as the Pro plan it replaces: nobody loses a feature.
        bind.execute(
            sa.text(
                "INSERT INTO subscription_plans (id, name, display_name, description, "
                "price_monthly, currency, stripe_price_id, max_scans_per_month, "
                "max_cloud_accounts, has_ai_chat, has_impact_tracking, "
                "has_email_notifications, has_api_access, has_priority_support, is_active, "
                "created_at, updated_at) VALUES (:id, 'starter', 'Starter', "
                ":description, 149.00, 'EUR', NULL, NULL, 5, true, true, true, false, "
                "false, true, now(), now())"
            ),
            {
                "id": uuid.uuid4(),
                "description": "Every resource in detail, for cloud bills under 5 kEUR a month",
            },
        )

    bind.execute(
        sa.text("UPDATE subscription_plans SET is_active = false WHERE name IN :names").bindparams(
            sa.bindparam("names", expanding=True)
        ),
        {"names": list(RETIRED_PLANS)},
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text("UPDATE subscription_plans SET is_active = true WHERE name IN :names").bindparams(
            sa.bindparam("names", expanding=True)
        ),
        {"names": list(RETIRED_PLANS)},
    )

    in_use = bind.execute(
        sa.text(
            "SELECT count(*) FROM user_subscriptions us "
            "JOIN subscription_plans sp ON sp.id = us.plan_id WHERE sp.name = 'starter'"
        )
    ).scalar()
    if in_use:
        # Keep the row so those subscriptions stay valid; just stop selling it.
        bind.execute(
            sa.text("UPDATE subscription_plans SET is_active = false WHERE name = 'starter'")
        )
    else:
        bind.execute(sa.text("DELETE FROM subscription_plans WHERE name = 'starter'"))
