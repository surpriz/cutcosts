"""AWS role connection: one account per (organization, provider, identifier)

Revision ID: 009_aws_role_connection
Revises: 008_orgs_and_findings
Create Date: 2026-12-20

- unique (organization_id, provider, account_identifier) on cloud_accounts;
- check constraint: an account connected by role holds no stored secret.

The unique constraint refuses to apply over duplicates instead of deleting
anything: the migration stops and names how many groups to clean by hand.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "009_aws_role_connection"
down_revision: Union[str, None] = "008_orgs_and_findings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    duplicates = bind.execute(
        sa.text(
            "SELECT count(*) FROM ("
            " SELECT 1 FROM cloud_accounts WHERE organization_id IS NOT NULL"
            " GROUP BY organization_id, provider, account_identifier HAVING count(*) > 1"
            ") d"
        )
    ).scalar()
    if duplicates:
        raise RuntimeError(
            f"{duplicates} duplicated (organization, provider, account) group(s) in "
            "cloud_accounts. Remove the duplicates, then run the migration again."
        )

    op.create_unique_constraint(
        "uq_cloud_accounts_org_provider_identifier",
        "cloud_accounts",
        ["organization_id", "provider", "account_identifier"],
    )
    op.create_check_constraint(
        "ck_cloud_accounts_role_without_secret",
        "cloud_accounts",
        "connection_method <> 'role' OR credentials_encrypted IS NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_cloud_accounts_role_without_secret", "cloud_accounts", type_="check")
    op.drop_constraint(
        "uq_cloud_accounts_org_provider_identifier", "cloud_accounts", type_="unique"
    )
