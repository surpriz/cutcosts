"""Dated exchange rates and monthly cloud bills, needed by the health score

Revision ID: 013_fx_rates_and_cloud_bills
Revises: 012_starter_pricing_grid
Create Date: 2026-12-24
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "013_fx_rates_and_cloud_bills"
down_revision: Union[str, None] = "012_starter_pricing_grid"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "fx_rates",
        sa.Column("rate_date", sa.Date(), primary_key=True),
        sa.Column("currency", sa.String(3), primary_key=True),
        sa.Column("units_per_eur", sa.Numeric(18, 8), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "cloud_bills",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "organization_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "cloud_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("cloud_accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(14, 4), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("fetched_at", sa.DateTime(), nullable=False),
        sa.UniqueConstraint("cloud_account_id", "month", name="uq_cloud_bills_account_month"),
    )
    op.create_index("ix_cloud_bills_organization_id", "cloud_bills", ["organization_id"])
    op.create_index("ix_cloud_bills_cloud_account_id", "cloud_bills", ["cloud_account_id"])


def downgrade() -> None:
    op.drop_table("cloud_bills")
    op.drop_table("fx_rates")
