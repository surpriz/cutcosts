"""Customer data belongs to an organization (V0-06)

Revision ID: 010_org_scoped_data
Revises: 008_orgs_and_findings
Create Date: 2026-12-20

- cloud_accounts.organization_id becomes mandatory: every route now filters
  by organization, and an account without one would be invisible;
- detection_rules gets its organization: rules are shared by the members of
  an organization, and a scan applies the rules of the account's organization.
  user_id stays, as the member who last saved the rule.

Rows that predate organizations are attached to their user's organization
(the oldest membership, as the application does), created if missing.
"""

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic
revision: str = "010_org_scoped_data"
down_revision: Union[str, None] = "008_orgs_and_findings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)

# The organization a user works in: the oldest membership, like
# app.services.organizations.get_organization_for_user.
USER_ORGANIZATION = """
    SELECT m.organization_id FROM members m
    WHERE m.user_id = {table}.user_id
    ORDER BY m.created_at ASC, m.id ASC
    LIMIT 1
"""


def _ensure_organizations_for_orphan_users() -> None:
    """Create a personal organization for users that own data but have none."""
    bind = op.get_bind()
    user_ids = [
        row[0]
        for row in bind.execute(
            sa.text(
                """
                SELECT DISTINCT owner.user_id FROM (
                    SELECT user_id FROM cloud_accounts WHERE organization_id IS NULL
                    UNION
                    SELECT user_id FROM detection_rules
                ) AS owner
                WHERE NOT EXISTS (SELECT 1 FROM members m WHERE m.user_id = owner.user_id)
                """
            )
        )
    ]
    for user_id in user_ids:
        organization_id = uuid.uuid4()
        bind.execute(
            sa.text(
                "INSERT INTO organizations (id, name, type, locale, display_currency, tier) "
                "VALUES (:id, 'My organization', 'direct', 'en', 'EUR', 'free')"
            ),
            {"id": organization_id},
        )
        bind.execute(
            sa.text(
                "INSERT INTO members (id, organization_id, user_id, role, mfa_enabled) "
                "VALUES (:id, :organization_id, :user_id, 'owner', false)"
            ),
            {"id": uuid.uuid4(), "organization_id": organization_id, "user_id": user_id},
        )
        bind.execute(
            sa.text(
                "INSERT INTO managed_clients (id, organization_id, name, is_default) "
                "VALUES (:id, :organization_id, 'Default', true)"
            ),
            {"id": uuid.uuid4(), "organization_id": organization_id},
        )


def upgrade() -> None:
    _ensure_organizations_for_orphan_users()

    # cloud_accounts: attach the remaining accounts, then require the tenant.
    op.execute(
        f"""
        UPDATE cloud_accounts
        SET organization_id = ({USER_ORGANIZATION.format(table="cloud_accounts")})
        WHERE organization_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE cloud_accounts
        SET client_id = (
            SELECT c.id FROM managed_clients c
            WHERE c.organization_id = cloud_accounts.organization_id
            ORDER BY c.is_default DESC, c.created_at ASC
            LIMIT 1
        )
        WHERE client_id IS NULL
        """
    )
    op.alter_column("cloud_accounts", "organization_id", existing_type=UUID, nullable=False)

    # detection_rules: one set of rules per organization.
    op.add_column("detection_rules", sa.Column("organization_id", UUID, nullable=True))
    op.execute(
        f"""
        UPDATE detection_rules
        SET organization_id = ({USER_ORGANIZATION.format(table="detection_rules")})
        """
    )
    # Two members could have saved a rule for the same type: keep the latest.
    op.execute(
        """
        DELETE FROM detection_rules d
        USING detection_rules newer
        WHERE d.organization_id = newer.organization_id
          AND d.resource_type = newer.resource_type
          AND (d.updated_at, d.id) < (newer.updated_at, newer.id)
        """
    )
    op.alter_column("detection_rules", "organization_id", existing_type=UUID, nullable=False)
    op.create_foreign_key(
        "fk_detection_rules_organization",
        "detection_rules",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_detection_rules_organization_id", "detection_rules", ["organization_id"])
    op.create_unique_constraint(
        "uq_detection_rules_organization_resource_type",
        "detection_rules",
        ["organization_id", "resource_type"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "uq_detection_rules_organization_resource_type", "detection_rules", type_="unique"
    )
    op.drop_index("ix_detection_rules_organization_id", table_name="detection_rules")
    op.drop_constraint("fk_detection_rules_organization", "detection_rules", type_="foreignkey")
    op.drop_column("detection_rules", "organization_id")

    op.alter_column("cloud_accounts", "organization_id", existing_type=UUID, nullable=True)
