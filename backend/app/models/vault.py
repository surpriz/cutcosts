"""Vault tables: organization keys, third-party tokens, traces of erasure.

Only ``app/vault`` reads or writes them.
"""

import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, Integer, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.core.database import Base


class OrganizationKey(Base):
    """The key of one organization, wrapped by a master key kept out of the database."""

    __tablename__ = "organization_keys"

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        primary_key=True,
    )
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    master_key_id: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<OrganizationKey of {self.organization_id}>"


class ServiceToken(Base):
    """A secret given by a customer for a third-party service.

    One per service and ``slot``. The slot is empty for a service that needs a
    single token; Slack and Teams hold one secret per channel.
    """

    __tablename__ = "service_tokens"
    __table_args__ = (
        UniqueConstraint("organization_id", "service", "slot", name="uq_service_tokens_slot"),
    )

    # Set before encryption: the ciphertext is bound to it.
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    service: Mapped[str] = mapped_column(String(30), nullable=False)
    slot: Mapped[str] = mapped_column(String(100), default="", server_default="", nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    last_four: Mapped[str] = mapped_column(String(4), nullable=False)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    rotated_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(nullable=True)

    def __repr__(self) -> str:
        return f"<ServiceToken {self.id} {self.service}>"


class VaultErasure(Base):
    """Proof that the tokens of a deleted organization were erased.

    No foreign key on purpose: the audit trail goes away with the organization,
    this row stays. It holds no name and no token.
    """

    __tablename__ = "vault_erasures"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, index=True
    )
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    erased_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
