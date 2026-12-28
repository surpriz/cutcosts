"""API schemas of the unified findings (V0-09, V0-10, V0-13).

Free / paid (master plan, section 11): two separate models, so a route cannot
leak a paid field by forgetting to blank it.
- paid: ``FindingOut``, every field;
- free: ``FindingPreview``, which has no field for what identifies the resource
  (name, region, owner), its unit cost, the evidence, the reason typed by the
  user or how to fix it. ``resource_identifier`` is a constant mask. Kind of
  resource, saving, severity, environment and status stay.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.enums import Environment, FindingStatus

# Never a part of the real identifier: an ARN or a bucket name says too much.
MASKED_IDENTIFIER: Literal["••••••••"] = "••••••••"


class _FindingCommon(BaseModel):
    id: uuid.UUID
    cloud_account_id: uuid.UUID
    provider: str
    resource_type: str
    control_id: str
    title_en: str
    title_fr: str
    action_type: str
    finding_category: str
    severity: str
    environment: str
    status: str
    snoozed_until: datetime | None
    monthly_saving: Decimal
    currency: str
    priority_score: Decimal
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None


class FindingPreview(_FindingCommon):
    """What a free account sees. Extra data is refused, not dropped."""

    model_config = ConfigDict(extra="forbid")

    redacted: Literal[True] = True
    resource_identifier: Literal["••••••••"] = MASKED_IDENTIFIER


class FindingOut(_FindingCommon):
    redacted: Literal[False] = False
    resource_pk: uuid.UUID
    environment_locked: bool
    ignore_reason: str | None
    resource_identifier: str
    resource_name: str | None
    region: str | None
    owner: str | None
    owner_locked: bool
    monthly_cost: Decimal | None
    evidence: dict[str, Any] | None
    fix_guidance: dict[str, Any] | None


class FindingPage(BaseModel):
    items: list[FindingOut | FindingPreview]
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
