"""API schemas of the unified findings (V0-09, V0-10).

Free / paid (master plan, section 11). Provisional, finalized by V0-13:
- paid: every field;
- free: what identifies the resource or tells how to fix it is withheld
  (``resource_identifier``, ``resource_name``, ``region``, ``owner``,
  ``monthly_cost``, ``evidence``, ``fix_guidance`` are null and ``redacted``
  is true). Kind of resource, saving, severity, environment and status stay.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.enums import Environment, FindingStatus


class FindingOut(BaseModel):
    id: uuid.UUID
    cloud_account_id: uuid.UUID
    resource_pk: uuid.UUID
    resource_type: str
    control_id: str
    title_en: str
    title_fr: str
    action_type: str
    finding_category: str
    severity: str
    environment: str
    environment_locked: bool
    status: str
    snoozed_until: datetime | None
    ignore_reason: str | None
    monthly_saving: Decimal
    currency: str
    priority_score: Decimal
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None
    redacted: bool
    # Withheld from free accounts.
    resource_identifier: str | None = None
    resource_name: str | None = None
    region: str | None = None
    owner: str | None = None
    owner_locked: bool | None = None
    monthly_cost: Decimal | None = None
    evidence: dict[str, Any] | None = None
    fix_guidance: dict[str, Any] | None = None


class FindingPage(BaseModel):
    items: list[FindingOut]
    total: int
    limit: int
    offset: int
    redacted: bool


class StatusChange(BaseModel):
    """``resolved`` is not accepted: only a scan resolves a finding."""

    model_config = ConfigDict(extra="forbid")

    status: FindingStatus
    reason: str | None = Field(default=None, max_length=2000)
    snoozed_until: datetime | None = None

    @model_validator(mode="after")
    def _naive_utc(self) -> "StatusChange":
        # Timestamps are stored as naive UTC.
        if self.snoozed_until is not None and self.snoozed_until.tzinfo is not None:
            self.snoozed_until = self.snoozed_until.astimezone(UTC).replace(tzinfo=None)
        return self


class ResourceCorrectionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    environment: Environment | None = None
    owner: str | None = Field(default=None, max_length=255)

    @model_validator(mode="after")
    def _something_to_change(self) -> "ResourceCorrectionIn":
        if self.environment is None and self.owner is None:
            raise ValueError("Give an environment, an owner, or both")
        return self


class ResourceOut(BaseModel):
    id: uuid.UUID
    resource_type: str
    environment: str
    environment_locked: bool
    owner: str
    owner_locked: bool
    findings_updated: int
