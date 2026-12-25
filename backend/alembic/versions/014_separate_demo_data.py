"""Keep demo data apart: one flag per organization, enforced by foreign keys

An organization and everything it holds is either demo or real. The composite
foreign keys make PostgreSQL refuse a demo row without the flag, and a real
row inside a demo organization.

Revision ID: 014_separate_demo_data
Revises: 013_fx_rates_and_cloud_bills
Create Date: 2026-12-25
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "014_separate_demo_data"
down_revision: Union[str, None] = "013_fx_rates_and_cloud_bills"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# (constraint, table, column holding the parent id, parent table)
DEMO_FOREIGN_KEYS = (
    ("fk_cloud_accounts_organization_demo", "cloud_accounts", "organization_id", "organizations"),
    ("fk_findings_organization_demo", "findings", "organization_id", "organizations"),
    ("fk_savings_ledger_organization_demo", "savings_ledger", "organization_id", "organizations"),
    ("fk_scans_cloud_account_demo", "scans", "cloud_account_id", "cloud_accounts"),
)


def upgrade() -> None:
    for table in ("organizations", "cloud_accounts"):
        op.add_column(
            table,
            sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        op.create_unique_constraint(f"uq_{table}_id_is_demo", table, ["id", "is_demo"])
    for name, table, column, parent in DEMO_FOREIGN_KEYS:
        op.create_foreign_key(
            name, table, parent, [column, "is_demo"], ["id", "is_demo"], ondelete="CASCADE"
        )


def downgrade() -> None:
    # Without the flag on organizations, demo rows would pass for real ones.
    # A user who also belongs to a real organization is kept.
    op.execute(
        """
        DELETE FROM users WHERE id IN (
            SELECT m.user_id FROM members m
            JOIN organizations o ON o.id = m.organization_id
            GROUP BY m.user_id HAVING bool_and(o.is_demo)
        )
        """
    )
    op.execute("DELETE FROM organizations WHERE is_demo")
    for name, table, _, _ in reversed(DEMO_FOREIGN_KEYS):
        op.drop_constraint(name, table, type_="foreignkey")
    for table in ("cloud_accounts", "organizations"):
        op.drop_constraint(f"uq_{table}_id_is_demo", table, type_="unique")
        op.drop_column(table, "is_demo")
