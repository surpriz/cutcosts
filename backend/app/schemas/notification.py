"""API schemas of the notification settings (V1-04)."""

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, SecretStr, model_validator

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
    # One or the other: an email address, or a connected chat channel.
    address: EmailStr | None = None
    channel_id: uuid.UUID | None = None
    locale: Locale = "en"

    @model_validator(mode="after")
    def one_target(self) -> "RuleIn":
        if (self.address is None) == (self.channel_id is None):
            raise ValueError("give an address or a channel")
        return self


class RuleOut(BaseModel):
    id: uuid.UUID
    match: str
    address: str
    channel: Literal["email", "slack", "teams"]
    status: Literal["active", "pending", "declined", "broken"]
    is_member: bool


class NotificationSettingsOut(BaseModel):
    # False on a free plan: nothing is sent and no rule can be added.
    available: bool
    can_edit_rules: bool
    preferences: PreferencesOut
    rules: list[RuleOut]
    # Owners seen on the resources, to fill the form. Paid only.
    known_owners: list[str]


class ChatChannelOut(BaseModel):
    """A connected channel. Its address never comes back."""

    id: uuid.UUID
    service: Literal["slack", "teams"]
    name: str
    workspace_name: str | None
    status: Literal["connected", "broken"]
    preferences: PreferencesOut


class ChatChannelsOut(BaseModel):
    # False when the plan has no chat alert: channels can then only be removed.
    available: bool
    can_edit: bool
    # Services this server can connect.
    services: list[Literal["slack", "teams"]]
    channels: list[ChatChannelOut]


class SlackStartOut(BaseModel):
    url: str


class SlackFinishIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: SecretStr = Field(min_length=1, max_length=500)
    state: str = Field(min_length=1, max_length=300)
    locale: Locale = "en"


class TeamsConnectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    url: SecretStr = Field(min_length=1, max_length=4096)
    locale: Locale = "en"


class DisconnectedOut(BaseModel):
    # True only when the service confirmed that our access is over.
    revoked: bool


class LinkIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=1, max_length=300)


class UnsubscribeIn(LinkIn):
    everything: bool = False


class UnsubscribeOut(BaseModel):
    event: str
    everything: bool
