"""Say when a health score misses some checks

A control AWS refuses to run used to freeze the score for good. The score is now
stored anyway, flagged: the flaws of the missing checks are unknown.

Revision ID: 017_score_checks_incomplete
Revises: 016_scan_timings
Create Date: 2026-12-26
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "017_score_checks_incomplete"
down_revision: Union[str, None] = "016_scan_timings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "health_scores",
        sa.Column("checks_incomplete", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("health_scores", "checks_incomplete")
