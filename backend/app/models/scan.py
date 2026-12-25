"""Scan database model."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.core.database import Base


class ScanStatus(str, Enum):
    """Scan status enumeration."""

    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class ScanType(str, Enum):
    """Scan type enumeration."""

    MANUAL = "manual"
    SCHEDULED = "scheduled"
    INVENTORY = "inventory"


class Scan(Base):
    """Scan job model."""

    __tablename__ = "scans"
    __table_args__ = (
        # Same demo flag as the account: demo and real scans never mix (V0-16).
        ForeignKeyConstraint(
            ["cloud_account_id", "is_demo"],
            ["cloud_accounts.id", "cloud_accounts.is_demo"],
            name="fk_scans_cloud_account_demo",
            ondelete="CASCADE",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        index=True,
    )
    cloud_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("cloud_accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default=ScanStatus.PENDING.value,
        nullable=False,
        index=True,
    )
    scan_type: Mapped[str] = mapped_column(
        String(20),
        default=ScanType.MANUAL.value,
        nullable=False,
    )
    total_resources_scanned: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )
    orphan_resources_found: Mapped[int] = mapped_column(
        Integer,
        default=0,
        nullable=False,
    )
    estimated_monthly_waste: Mapped[float] = mapped_column(
        Float,
        default=0.0,
        nullable=False,
    )
    error_message: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True,
    )
    celery_task_id: Mapped[str | None] = mapped_column(
        String(100),
        nullable=True,
        index=True,
    )
    # Demo scans are never mixed with real customer data (V0-16).
    is_demo: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
    )
    # Version of the checks engine that produced the findings of this scan.
    engine_version: Mapped[str | None] = mapped_column(
        String(50),
        nullable=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        nullable=True,
    )
    # Measured by the worker (V0-14); null on scans that ran before it.
    # Whole task, inventory included: how long the worker was busy.
    duration_seconds: Mapped[Decimal | None] = mapped_column(Numeric(10, 3), nullable=True)
    # When the first finding of this scan became visible to the customer.
    first_finding_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # One entry per step, see app/domain/scan_timing.py. Never exposed by the API.
    step_timings: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        server_default=func.now(),
        nullable=False,
    )

    # Relationships
    cloud_account: Mapped["CloudAccount"] = relationship(  # type: ignore
        "CloudAccount",
        back_populates="scans",
        foreign_keys=[cloud_account_id],
    )
    orphan_resources: Mapped[list["OrphanResource"]] = relationship(  # type: ignore
        "OrphanResource",
        back_populates="scan",
        cascade="all, delete-orphan",
    )
    all_resources: Mapped[list["AllCloudResource"]] = relationship(  # type: ignore
        "AllCloudResource",
        back_populates="scan",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        """String representation."""
        return f"<Scan {self.id} - {self.status}>"
