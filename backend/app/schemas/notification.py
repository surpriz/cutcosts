"""API schemas of the notification settings (V1-04)."""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

Locale = Literal["en", "fr"]


class PreferencesOut(BaseModel):
    new_findings: bool
    snooze_expired: bool
    weekly_digest: bool
    locale: str


class PreferencesIn(BaseModel):
    """Only what is sent changes."""

    model_config = ConfigDict(extra="forbid")

    new_findings: bool = True
    snooze_expired: bool = True
    weekly_digest: bool = True
    locale: Locale = "en"


class RuleIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    match: str = Field(min_length=1, max_length=255)
    address: EmailStr
    locale: Locale = "en"


class RuleOut(BaseModel):
    id: uuid.UUID
    match: str
    address: str
    status: Literal["active", "pending", "declined"]
    is_member: bool


class NotificationSettingsOut(BaseModel):
    # False on a free plan: nothing is sent and no rule can be added.
    available: bool
    can_edit_rules: bool
    preferences: PreferencesOut
    rules: list[RuleOut]
    # Owners seen on the resources, to fill the form. Paid only.
    known_owners: list[str]


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=300)


class UnsubscribeIn(LinkIn):
    everything: bool = False


class UnsubscribeOut(BaseModel):
    event: str
    everything: bool
