"""Monthly executive report

- reports: the PDF itself instead of an address (the API and the worker share no
  disk), its status, when it was emailed, and the demo flag of its organization;
- one report per client, month and language;
- members.report_emails: whether an owner gets the monthly email.

Revision ID: 019_executive_reports
Revises: 018_azure_app_consent
Create Date: 2026-12-29
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "019_executive_reports"
down_revision: Union[str, None] = "018_azure_app_consent"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Never written before this version.
    op.drop_column("reports", "pdf_url")
    op.add_column("reports", sa.Column("pdf", sa.LargeBinary(), nullable=True))
    op.add_column(
        "reports",
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
    )
    op.add_column(
        "reports",
        sa.Column("requested_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.add_column("reports", sa.Column("emailed_at", sa.DateTime(), nullable=True))
    op.add_column(
        "reports", sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_foreign_key(
        "fk_reports_organization_demo",
        "reports",
        "organizations",
        ["organization_id", "is_demo"],
        ["id", "is_demo"],
        ondelete="CASCADE",
    )
    op.create_unique_constraint(
        "uq_reports_client_period_locale", "reports", ["client_id", "period", "locale"]
    )
    op.add_column(
        "members",
        sa.Column("report_emails", sa.Boolean(), nullable=False, server_default=sa.true()),
    )


def downgrade() -> None:
    op.drop_column("members", "report_emails")
    # Without their PDF, the rows would announce reports that no longer exist.
    op.execute("DELETE FROM reports")
    op.drop_constraint("uq_reports_client_period_locale", "reports", type_="unique")
    op.drop_constraint("fk_reports_organization_demo", "reports", type_="foreignkey")
    for column in ("is_demo", "emailed_at", "requested_at", "status", "pdf"):
        op.drop_column("reports", column)
    op.add_column("reports", sa.Column("pdf_url", sa.String(1024), nullable=True))
