"""Measured scan durations, needed to follow the time to first result (V0-14)

Revision ID: 016_scan_timings
Revises: 015_plan_finding_details
Create Date: 2026-12-25
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "016_scan_timings"
down_revision: Union[str, None] = "015_plan_finding_details"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Nullable, never backfilled: older scans were not measured.
    op.add_column("scans", sa.Column("duration_seconds", sa.Numeric(10, 3), nullable=True))
    op.add_column("scans", sa.Column("first_finding_at", sa.DateTime(), nullable=True))
    op.add_column("scans", sa.Column("step_timings", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("scans", "step_timings")
    op.drop_column("scans", "first_finding_at")
    op.drop_column("scans", "duration_seconds")
