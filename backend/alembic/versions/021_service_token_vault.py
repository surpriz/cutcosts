"""Vault of third-party tokens (rule 7.3)

- organization_keys: one key per organization, wrapped by the master key file;
- service_tokens: the encrypted tokens;
- vault_erasures: what was erased with a deleted organization.

Downgrading erases every stored token: customers have to enter them again.

Revision ID: 021_service_token_vault
Revises: 020_notifications
Create Date: 2026-12-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "021_service_token_vault"
down_revision: Union[str, None] = "020_notifications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID = postgresql.UUID(as_uuid=True)


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(), server_default=sa.func.now(), nullable=False)


def upgrade() -> None:
    op.create_table(
        "organization_keys",
        sa.Column(
            "organization_id",
            UUID,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("wrapped_key", sa.LargeBinary(), nullable=False),
        sa.Column("master_key_id", sa.String(40), nullable=False),
        _now("created_at"),
        _now("updated_at"),
    )
    op.create_table(
        "service_tokens",
        sa.Column("id", UUID, primary_key=True),
        sa.Column(
            "organization_id",
            UUID,
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("service", sa.String(30), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("last_four", sa.String(4), nullable=False),
        sa.Column(
            "created_by", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True
        ),
        _now("created_at"),
        sa.Column("rotated_at", sa.DateTime(), nullable=True),
        sa.Column("last_used_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("organization_id", "service", name="uq_service_tokens_service"),
    )
    op.create_index("ix_service_tokens_organization_id", "service_tokens", ["organization_id"])
    op.create_table(
        "vault_erasures",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("organization_id", UUID, nullable=False),
        sa.Column("token_count", sa.Integer(), nullable=False),
        _now("erased_at"),
    )
    op.create_index("ix_vault_erasures_organization_id", "vault_erasures", ["organization_id"])


def downgrade() -> None:
    op.drop_table("vault_erasures")
    op.drop_table("service_tokens")
    op.drop_table("organization_keys")
