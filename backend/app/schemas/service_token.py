"""API schemas of the token vault (rule 7.3). No answer holds a token."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, SecretStr

from app.domain.enums import TokenService


class TokenIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: SecretStr


class ServiceTokenIn(TokenIn):
    service: TokenService


class ServiceTokenOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    service: TokenService
    last_four: str
    created_at: datetime
    rotated_at: datetime | None
    last_used_at: datetime | None


class ServiceTokensOut(BaseModel):
    # Adding and replacing are paid. Reading this list and revoking never are.
    can_write: bool
    # Services that accept a new token.
    services: list[TokenService]
    tokens: list[ServiceTokenOut]
