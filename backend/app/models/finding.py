"""Unified Asset x Cost x Risk model.

A waste finding and a security finding are the same object, ``Finding``, so
they can be ranked together. Amounts are ``Numeric`` with their ISO 4217
currency, never ``Float``.

The legacy tables ``orphan_resources`` and ``all_cloud_resources`` are left
untouched: existing detections are linked to this model in V0-07.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import JSON, UUID
from sqlalchemy.orm import Mapped, deferred, mapped_column
from sqlalchemy.sql import func

from app.core.database import Base
from app.domain.enums import (
    UNASSIGNED_OWNER,
    ControlSource,
    Environment,
    FindingStatus,
    RemediationType,
    ReportStatus,
)

MONEY = Numeric(14, 4)
SCORE = Numeric(14, 4)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4, index=True)


def _organization_fk() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )


class Resource(Base):
    """An inventoried cloud resource, with a stable identity across scans."""

    __tablename__ = "resources"
    __table_args__ = (
        UniqueConstraint(
            "cloud_account_id", "resource_type", "resource_id", name="uq_resources_identity"
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    cloud_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("cloud_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Identifier given by the cloud provider (ARN, volume id, account id...).
    resource_id: Mapped[str] = mapped_column(String(512), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    name: Mapped[str | None] = mapped_column(String(512), nullable=True)
    region: Mapped[str | None] = mapped_column(String(64), nullable=True)
    environment: Mapped[str] = mapped_column(
        String(20), default=Environment.UNKNOWN.value, nullable=False
    )
    # True once a user corrected the environment: scans must not overwrite it.
    environment_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    owner: Mapped[str] = mapped_column(String(255), default=UNASSIGNED_OWNER, nullable=False)
    owner_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    tags: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    cost_monthly: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    last_activity_at: Mapped[datetime | None] = mapped_column(nullable=True)
    managed_by_iac: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)

    def __repr__(self) -> str:
        return f"<Resource {self.resource_type}:{self.resource_id}>"


class Control(Base):
    """A CutCosts control. The id is the public one, e.g. ``AWS-01``."""

    __tablename__ = "controls"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    title_en: Mapped[str] = mapped_column(String(255), nullable=False)
    title_fr: Mapped[str] = mapped_column(String(255), nullable=False)
    source: Mapped[str] = mapped_column(
        String(20), default=ControlSource.INTERNAL.value, nullable=False
    )
    action_type: Mapped[str] = mapped_column(String(20), nullable=False)
    finding_category: Mapped[str] = mapped_column(String(30), nullable=False)
    default_severity: Mapped[str] = mapped_column(String(20), nullable=False)
    # Compliance mappings: {"nis2": [...], "iso27001": [...], ...}. Filled from V2.
    mappings: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    def __repr__(self) -> str:
        return f"<Control {self.id}>"


class Finding(Base):
    """One problem on one resource. Deduplicated across scans by ``dedup_key``."""

    __tablename__ = "findings"
    __table_args__ = (
        Index("ix_findings_org_status_priority", "organization_id", "status", "priority_score"),
        # Same demo flag as the organization: demo and real rows never mix (V0-16).
        ForeignKeyConstraint(
            ["organization_id", "is_demo"],
            ["organizations.id", "organizations.is_demo"],
            name="fk_findings_organization_demo",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    cloud_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("cloud_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    # Mandatory: no "floating" finding. Account-level controls point to the
    # synthetic resource of type "account".
    resource_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("resources.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    control_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("controls.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    action_type: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    finding_category: Mapped[str] = mapped_column(String(30), nullable=False)
    severity: Mapped[str] = mapped_column(String(20), nullable=False)
    environment: Mapped[str] = mapped_column(
        String(20), default=Environment.UNKNOWN.value, nullable=False
    )
    owner: Mapped[str] = mapped_column(String(255), default=UNASSIGNED_OWNER, nullable=False)
    monthly_cost: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), nullable=False)
    # Explicit 0 for a pure risk.
    monthly_saving: Mapped[Decimal] = mapped_column(MONEY, default=Decimal("0"), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    # In euros, computed after currency conversion (domain/scoring.py).
    priority_score: Mapped[Decimal] = mapped_column(SCORE, default=Decimal("0"), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default=FindingStatus.OPEN.value, nullable=False, index=True
    )
    snoozed_until: Mapped[datetime | None] = mapped_column(nullable=True)
    ignore_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    fix_guidance: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # When it was announced as critical or high. Empty again once it comes back.
    alerted_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_scan_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("scans.id", ondelete="SET NULL"), nullable=True
    )
    # sha256(cloud_account_id, control_id, resource_id)
    dedup_key: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    def __repr__(self) -> str:
        return f"<Finding {self.control_id} {self.status}>"


class Remediation(Base):
    """A correction applied to a finding. Manual only before V2."""

    __tablename__ = "remediations"

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    finding_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("findings.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    type: Mapped[str] = mapped_column(
        String(20), default=RemediationType.MANUAL.value, nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    author: Mapped[str] = mapped_column(String(255), nullable=False)
    simulated_at: Mapped[datetime | None] = mapped_column(nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    rolled_back_at: Mapped[datetime | None] = mapped_column(nullable=True)
    log: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class HealthScore(Base):
    """Dated health score of one managed client."""

    __tablename__ = "health_scores"
    __table_args__ = (UniqueConstraint("client_id", "date", name="uq_health_scores_client_date"),)

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("managed_clients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    date: Mapped[datetime] = mapped_column(Date, nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    risk_penalty: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    waste_penalty: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=False)
    # True when the monthly bill was unknown and the waste penalty left at 0.
    partial: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # True when some checks could not run on one of the accounts: the flaws they
    # look for are unknown, so the real score may be lower.
    checks_incomplete: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )


class Report(Base):
    """Monthly executive report of a managed client (V1-03).

    The PDF is stored here: the API and the worker share no disk, and it goes
    away with its organization.
    """

    __tablename__ = "reports"
    __table_args__ = (
        UniqueConstraint("client_id", "period", "locale", name="uq_reports_client_period_locale"),
        # Same demo flag as the organization: demo and real rows never mix (V0-16).
        ForeignKeyConstraint(
            ["organization_id", "is_demo"],
            ["organizations.id", "organizations.is_demo"],
            name="fk_reports_organization_demo",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    client_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("managed_clients.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    period: Mapped[str] = mapped_column(String(7), nullable=False)  # YYYY-MM
    locale: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        default=ReportStatus.PENDING.value,
        server_default=ReportStatus.PENDING.value,
        nullable=False,
    )
    # Loaded only when asked for: lists do not carry the files.
    pdf: Mapped[bytes | None] = deferred(mapped_column(LargeBinary, nullable=True))
    requested_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    # Set once the owners got the monthly email: it is sent once.
    emailed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    is_demo: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=false(), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)


class SavingsLedger(Base):
    """Savings identified, then realized. Feeds the guarantee and the public counter.

    Never sum it directly: ``app/services/savings.py`` leaves demo data out.
    """

    __tablename__ = "savings_ledger"
    __table_args__ = (
        # Same demo flag as the organization: demo and real rows never mix (V0-16).
        ForeignKeyConstraint(
            ["organization_id", "is_demo"],
            ["organizations.id", "organizations.is_demo"],
            name="fk_savings_ledger_organization_demo",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    organization_id: Mapped[uuid.UUID] = _organization_fk()
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("managed_clients.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    finding_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("findings.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    amount: Mapped[Decimal] = mapped_column(MONEY, nullable=False)  # per month
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    identified_at: Mapped[datetime] = mapped_column(server_default=func.now(), nullable=False)
    realized_at: Mapped[datetime | None] = mapped_column(nullable=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
