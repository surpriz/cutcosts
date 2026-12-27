"""Azure connection without a customer secret

- azure_tenant_id and azure_principal_id on cloud_accounts: identifiers of the
  customer tenant and of the CutCosts application in it;
- the check constraint now covers every connection method: only a legacy_keys
  account may hold a stored secret.

Revision ID: 018_azure_app_consent
Revises: 017_score_checks_incomplete
Create Date: 2026-12-27
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

revision: str = "018_azure_app_consent"
down_revision: Union[str, None] = "017_score_checks_incomplete"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("cloud_accounts", sa.Column("azure_tenant_id", sa.String(36), nullable=True))
    op.add_column("cloud_accounts", sa.Column("azure_principal_id", sa.String(36), nullable=True))
    op.drop_constraint("ck_cloud_accounts_role_without_secret", "cloud_accounts", type_="check")
    op.create_check_constraint(
        "ck_cloud_accounts_only_legacy_secret",
        "cloud_accounts",
        "connection_method = 'legacy_keys' OR credentials_encrypted IS NULL",
    )


def downgrade() -> None:
    op.drop_constraint("ck_cloud_accounts_only_legacy_secret", "cloud_accounts", type_="check")
    op.create_check_constraint(
        "ck_cloud_accounts_role_without_secret",
        "cloud_accounts",
        "connection_method <> 'role' OR credentials_encrypted IS NULL",
    )
    op.drop_column("cloud_accounts", "azure_principal_id")
    op.drop_column("cloud_accounts", "azure_tenant_id")
