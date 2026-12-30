"""Tenancy models: Organization, Member, ManagedClient, AuditLog.

An Organization is the paying customer (or an MSP). Every piece of customer
data hangs off an ``organization_id`` and is filtered by it.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, String, UniqueConstraint, false, true
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.core.database import Base
from app.domain.enums import MemberRole, OrganizationType
from app.domain.money import DEFAULT_DISPLAY_CURRENCY


class Organization(Base):
    """A customer, or an MSP managing several clients."""

    __tablename__ = "organizations"
    __table_args__ = (
        # Target of the composite foreign keys that keep demo data apart (V0-16).
        UniqueConstraint("id", "is_demo", name="uq_organizations_id_is_demo"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[str] = mapped_column(
        String(20), default=OrganizationType.DIRECT.value, nullable=False
    )
    country: Mapped[str | None] = mapped_column(String(2), nullable=True)  # ISO 3166-1
    locale: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    display_currency: Mapped[str] = mapped_column(
        String(3), default=DEFAULT_DISPLAY_CURRENCY, nullable=False
    )
    tier: Mapped[str] = mapped_column(String(50), default="free", nullable=False)
    # Demo organization, only ever created by scripts/seed_demo.py. Its accounts,
    # findings and savings must carry the same flag: the database refuses a mix.
    is_demo: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        server_default=func.now(), onupdate=func.now(), nullable=False
    )

    def __repr__(self) -> str:
        return f"<Organization {self.id} {self.type}>"


class Member(Base):
    """Membership of a user in an organization."""

    __tablename__ = "members"
    __table_args__ = (
        UniqueConstraint("organization_id", "user_id", name="uq_members_organization_user"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(20), default=MemberRole.OWNER.value, nullable=False)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # Monthly executive report by email. Only owners get it.
    report_emails: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    def __repr__(self) -> str:
        return f"<Member {self.user_id} in {self.organization_id} as {self.role}>"


class ManagedClient(Base):
    """A client managed inside an organization.

    A direct customer has exactly one, created with the organization and never
    shown. An MSP has one per customer it manages (V2-12).
    """

    __tablename__ = "managed_clients"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    def __repr__(self) -> str:
        return f"<ManagedClient {self.id} of {self.organization_id}>"


class AuditLog(Base):
    """Append-only record of sensitive actions. Never holds a secret."""

    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # User id, or a system actor such as "system:scheduler".
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    action: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    target: Mapped[str | None] = mapped_column(String(255), nullable=True)
    at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False, index=True)
    # "metadata" is reserved by SQLAlchemy on declarative classes.
    details: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSON, nullable=True)

    def __repr__(self) -> str:
        return f"<AuditLog {self.action} by {self.actor}>"
