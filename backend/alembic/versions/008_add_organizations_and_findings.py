"""Add organizations (multi-tenant) and the unified finding model

Revision ID: 008_orgs_and_findings
Revises: 007_add_oauth_fields
Create Date: 2026-12-18

Foundations for the 2027 roadmap:
- tenancy: organizations, members, managed_clients, audit_logs;
- cloud_accounts gets its tenant and the columns for role-based connections,
  and no longer requires stored credentials;
- unified Asset x Cost x Risk model: resources, controls, findings,
  remediations, health_scores, reports, savings_ledger;
- scans can be flagged as demo.

Every existing user gets one organization, one owner membership and one
default client. Legacy tables are left untouched.
"""

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic
revision: str = "008_orgs_and_findings"
down_revision: Union[str, None] = "007_add_oauth_fields"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)
MONEY = sa.Numeric(14, 4)


def _organization_fk() -> sa.Column:
    return sa.Column(
        "organization_id",
        UUID,
        sa.ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


def upgrade() -> None:
    # --- Tenancy -----------------------------------------------------------
    op.create_table(
        "organizations",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("type", sa.String(20), nullable=False, server_default="direct"),
        sa.Column("country", sa.String(2), nullable=True),
        sa.Column("locale", sa.String(10), nullable=False, server_default="en"),
        sa.Column("display_currency", sa.String(3), nullable=False, server_default="EUR"),
        sa.Column("tier", sa.String(50), nullable=False, server_default="free"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_organizations_id", "organizations", ["id"])

    op.create_table(
        "members",
        sa.Column("id", UUID, primary_key=True),
        _organization_fk(),
        sa.Column(
            "user_id",
            UUID,
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("role", sa.String(20), nullable=False, server_default="owner"),
        sa.Column("mfa_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("organization_id", "user_id", name="uq_members_organization_user"),
    )
    op.create_index("ix_members_id", "members", ["id"])

    op.create_table(
        "managed_clients",
        sa.Column("id", UUID, primary_key=True),
        _organization_fk(),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_managed_clients_id", "managed_clients", ["id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", UUID, primary_key=True),
        _organization_fk(),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("action", sa.String(100), nullable=False, index=True),
        sa.Column("target", sa.String(255), nullable=True),
        sa.Column("at", sa.DateTime(), nullable=False, server_default=sa.func.now(), index=True),
        sa.Column("metadata", sa.JSON(), nullable=True),
    )
    op.create_index("ix_audit_logs_id", "audit_logs", ["id"])

    # --- Existing tables ---------------------------------------------------
    op.add_column("cloud_accounts", sa.Column("organization_id", UUID, nullable=True))
    op.add_column("cloud_accounts", sa.Column("client_id", UUID, nullable=True))
    op.add_column(
        "cloud_accounts",
        sa.Column("connection_method", sa.String(20), nullable=False, server_default="legacy_keys"),
    )
    op.add_column("cloud_accounts", sa.Column("role_arn", sa.String(2048), nullable=True))
    op.add_column("cloud_accounts", sa.Column("external_id", sa.String(64), nullable=True))
    op.add_column(
        "cloud_accounts",
        sa.Column("connection_status", sa.String(20), nullable=False, server_default="connected"),
    )
    op.add_column(
        "cloud_accounts",
        sa.Column("billing_currency", sa.String(3), nullable=False, server_default="USD"),
    )
    op.create_foreign_key(
        "fk_cloud_accounts_organization",
        "cloud_accounts",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_cloud_accounts_client",
        "cloud_accounts",
        "managed_clients",
        ["client_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_cloud_accounts_organization_id", "cloud_accounts", ["organization_id"])
    op.create_index("ix_cloud_accounts_client_id", "cloud_accounts", ["client_id"])
    op.create_unique_constraint("uq_cloud_accounts_external_id", "cloud_accounts", ["external_id"])
    op.alter_column(
        "cloud_accounts",
        "credentials_encrypted",
        existing_type=sa.LargeBinary(),
        nullable=True,
    )

    op.add_column(
        "scans",
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("scans", sa.Column("engine_version", sa.String(50), nullable=True))

    op.add_column("user_subscriptions", sa.Column("organization_id", UUID, nullable=True))
    op.create_foreign_key(
        "fk_user_subscriptions_organization",
        "user_subscriptions",
        "organizations",
        ["organization_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "ix_user_subscriptions_organization_id", "user_subscriptions", ["organization_id"]
    )

    # --- Unified Asset x Cost x Risk model ---------------------------------
    op.create_table(
        "resources",
        sa.Column("id", UUID, primary_key=True),
        _organization_fk(),
        sa.Column(
            "cloud_account_id",
            UUID,
            sa.ForeignKey("cloud_accounts.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("resource_id", sa.String(512), nullable=False),
        sa.Column("resource_type", sa.String(100), nullable=False, index=True),
        sa.Column("name", sa.String(512), nullable=True),
        sa.Column("region", sa.String(64), nullable=True),
        sa.Column("environment", sa.String(20), nullable=False, server_default="unknown"),
        sa.Column("environment_locked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("owner", sa.String(255), nullable=False, server_default="unassigned"),
        sa.Column("owner_locked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("tags", sa.JSON(), nullable=True),
        sa.Column("cost_monthly", MONEY, nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("last_activity_at", sa.DateTime(), nullable=True),
        sa.Column("managed_by_iac", sa.Boolean(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint(
            "cloud_account_id", "resource_type", "resource_id", name="uq_resources_identity"
        ),
    )
    op.create_index("ix_resources_id", "resources", ["id"])

    op.create_table(
        "controls",
        sa.Column("id", sa.String(50), primary_key=True),
        sa.Column("provider", sa.String(50), nullable=False, index=True),
        sa.Column("title_en", sa.String(255), nullable=False),
        sa.Column("title_fr", sa.String(255), nullable=False),
        sa.Column("source", sa.String(20), nullable=False, server_default="internal"),
        sa.Column("action_type", sa.String(20), nullable=False),
        sa.Column("finding_category", sa.String(30), nullable=False),
        sa.Column("default_severity", sa.String(20), nullable=False),
        sa.Column("mappings", sa.JSON(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
    )

    op.create_table(
        "findings",
        sa.Column("id", UUID, primary_key=True),
        _organization_fk(),
        sa.Column(
            "cloud_account_id",
            UUID,
            sa.ForeignKey("cloud_accounts.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "resource_id",
            UUID,
            sa.ForeignKey("resources.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column(
            "control_id",
            sa.String(50),
            sa.ForeignKey("controls.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
        sa.Column("action_type", sa.String(20), nullable=False, index=True),
        sa.Column("finding_category", sa.String(30), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("environment", sa.String(20), nullable=False, server_default="unknown"),
        sa.Column("owner", sa.String(255), nullable=False, server_default="unassigned"),
        sa.Column("monthly_cost", MONEY, nullable=False, server_default="0"),
        sa.Column("monthly_saving", MONEY, nullable=False, server_default="0"),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("priority_score", MONEY, nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="open", index=True),
        sa.Column("snoozed_until", sa.DateTime(), nullable=True),
        sa.Column("ignore_reason", sa.Text(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("fix_guidance", sa.JSON(), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_seen_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column(
            "last_scan_id",
            UUID,
            sa.ForeignKey("scans.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("dedup_key", sa.String(64), nullable=False),
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_findings_id", "findings", ["id"])
    op.create_index("ix_findings_dedup_key", "findings", ["dedup_key"], unique=True)
    op.create_index(
        "ix_findings_org_status_priority",
        "findings",
        ["organization_id", "status", "priority_score"],
    )

    op.create_table(
        "remediations",
        sa.Column("id", UUID, primary_key=True),
        _organization_fk(),
        sa.Column(
            "finding_id",
            UUID,
            sa.ForeignKey("findings.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("type", sa.String(20), nullable=False, server_default="manual"),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("author", sa.String(255), nullable=False),
        sa.Column("simulated_at", sa.DateTime(), nullable=True),
        sa.Column("executed_at", sa.DateTime(), nullable=True),
        sa.Column("rolled_back_at", sa.DateTime(), nullable=True),
        sa.Column("log", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_remediations_id", "remediations", ["id"])

    op.create_table(
        "health_scores",
        sa.Column("id", UUID, primary_key=True),
        _organization_fk(),
        sa.Column(
            "client_id",
            UUID,
            sa.ForeignKey("managed_clients.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("risk_penalty", sa.Numeric(6, 2), nullable=False),
        sa.Column("waste_penalty", sa.Numeric(6, 2), nullable=False),
        sa.Column("partial", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.UniqueConstraint("client_id", "date", name="uq_health_scores_client_date"),
    )
    op.create_index("ix_health_scores_id", "health_scores", ["id"])

    op.create_table(
        "reports",
        sa.Column("id", UUID, primary_key=True),
        _organization_fk(),
        sa.Column(
            "client_id",
            UUID,
            sa.ForeignKey("managed_clients.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("pdf_url", sa.String(1024), nullable=True),
        sa.Column("locale", sa.String(10), nullable=False, server_default="en"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_reports_id", "reports", ["id"])

    op.create_table(
        "savings_ledger",
        sa.Column("id", UUID, primary_key=True),
        _organization_fk(),
        sa.Column(
            "client_id",
            UUID,
            sa.ForeignKey("managed_clients.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "finding_id",
            UUID,
            sa.ForeignKey("findings.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("identified_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("realized_at", sa.DateTime(), nullable=True),
        sa.Column("is_demo", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.create_index("ix_savings_ledger_id", "savings_ledger", ["id"])
    op.create_index("ix_savings_ledger_finding_id", "savings_ledger", ["finding_id"], unique=True)

    _backfill_organizations()


def _backfill_organizations() -> None:
    """One organization, one owner membership and one default client per user."""
    bind = op.get_bind()
    organizations = sa.table(
        "organizations",
        sa.column("id", UUID),
        sa.column("name", sa.String),
        sa.column("type", sa.String),
    )
    members = sa.table(
        "members",
        sa.column("id", UUID),
        sa.column("organization_id", UUID),
        sa.column("user_id", UUID),
        sa.column("role", sa.String),
    )
    clients = sa.table(
        "managed_clients",
        sa.column("id", UUID),
        sa.column("organization_id", UUID),
        sa.column("name", sa.String),
        sa.column("is_default", sa.Boolean),
    )
    cloud_accounts = sa.table(
        "cloud_accounts",
        sa.column("user_id", UUID),
        sa.column("organization_id", UUID),
        sa.column("client_id", UUID),
    )
    subscriptions = sa.table(
        "user_subscriptions",
        sa.column("user_id", UUID),
        sa.column("organization_id", UUID),
    )

    user_ids = [row[0] for row in bind.execute(sa.text("SELECT id FROM users ORDER BY created_at"))]
    for user_id in user_ids:
        organization_id = uuid.uuid4()
        client_id = uuid.uuid4()
        bind.execute(
            organizations.insert().values(id=organization_id, name="My organization", type="direct")
        )
        bind.execute(
            members.insert().values(
                id=uuid.uuid4(),
                organization_id=organization_id,
                user_id=user_id,
                role="owner",
            )
        )
        bind.execute(
            clients.insert().values(
                id=client_id,
                organization_id=organization_id,
                name="Default",
                is_default=True,
            )
        )
        bind.execute(
            cloud_accounts.update()
            .where(cloud_accounts.c.user_id == user_id)
            .values(organization_id=organization_id, client_id=client_id)
        )
        bind.execute(
            subscriptions.update()
            .where(subscriptions.c.user_id == user_id)
            .values(organization_id=organization_id)
        )


def downgrade() -> None:
    op.drop_table("savings_ledger")
    op.drop_table("reports")
    op.drop_table("health_scores")
    op.drop_table("remediations")
    op.drop_table("findings")
    op.drop_table("controls")
    op.drop_table("resources")

    op.drop_index("ix_user_subscriptions_organization_id", table_name="user_subscriptions")
    op.drop_constraint(
        "fk_user_subscriptions_organization", "user_subscriptions", type_="foreignkey"
    )
    op.drop_column("user_subscriptions", "organization_id")

    op.drop_column("scans", "engine_version")
    op.drop_column("scans", "is_demo")

    # Role-based accounts hold no stored credentials and cannot exist in the
    # previous schema, where the column is mandatory.
    op.execute("DELETE FROM cloud_accounts WHERE credentials_encrypted IS NULL")
    op.alter_column(
        "cloud_accounts",
        "credentials_encrypted",
        existing_type=sa.LargeBinary(),
        nullable=False,
    )
    op.drop_constraint("uq_cloud_accounts_external_id", "cloud_accounts", type_="unique")
    op.drop_index("ix_cloud_accounts_client_id", table_name="cloud_accounts")
    op.drop_index("ix_cloud_accounts_organization_id", table_name="cloud_accounts")
    op.drop_constraint("fk_cloud_accounts_client", "cloud_accounts", type_="foreignkey")
    op.drop_constraint("fk_cloud_accounts_organization", "cloud_accounts", type_="foreignkey")
    op.drop_column("cloud_accounts", "billing_currency")
    op.drop_column("cloud_accounts", "connection_status")
    op.drop_column("cloud_accounts", "external_id")
    op.drop_column("cloud_accounts", "role_arn")
    op.drop_column("cloud_accounts", "connection_method")
    op.drop_column("cloud_accounts", "client_id")
    op.drop_column("cloud_accounts", "organization_id")

    op.drop_table("audit_logs")
    op.drop_table("managed_clients")
    op.drop_table("members")
    op.drop_table("organizations")
