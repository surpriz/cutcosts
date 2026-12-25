"""Free / paid boundary carried by the plan

Revision ID: 014_plan_finding_details
Revises: 013_fx_rates_and_cloud_bills
Create Date: 2026-12-25

Adds ``subscription_plans.has_finding_details``: the plan shows resource names,
unit costs, corrections and history. True for every plan with a price,
retired ones included, so no current subscriber loses anything.
Prices and Stripe ids are not touched.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "014_plan_finding_details"
down_revision: Union[str, None] = "013_fx_rates_and_cloud_bills"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "subscription_plans",
        sa.Column("has_finding_details", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.execute("UPDATE subscription_plans SET has_finding_details = true WHERE price_monthly > 0")


def downgrade() -> None:
    op.drop_column("subscription_plans", "has_finding_details")
