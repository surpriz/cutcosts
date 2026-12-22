"""Staging marks new accounts verified at signup; production never does."""

from unittest.mock import patch

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.user import User

SIGNUP = {"email": "new@example.com", "password": "Str0ng!Passw0rd", "full_name": "New"}


async def _signup(client: AsyncClient, db: AsyncSession) -> User:
    with patch("app.api.v1.auth.email_service.send_verification_email", return_value=True) as send:
        response = await client.post("/api/v1/auth/register", json=SIGNUP)
    assert response.status_code == 201, response.text
    user = (await db.execute(select(User).where(User.email == SIGNUP["email"]))).scalar_one()
    await db.refresh(user)
    user.sent = send.called  # type: ignore[attr-defined]
    return user


@pytest.mark.parametrize(
    ("env", "flag", "verified"),
    [("staging", True, True), ("production", True, False), ("staging", False, False)],
)
async def test_auto_verify_only_outside_production(
    async_client: AsyncClient, db_session: AsyncSession, monkeypatch, env, flag, verified
) -> None:
    monkeypatch.setattr(settings, "APP_ENV", env)
    monkeypatch.setattr(settings, "AUTO_VERIFY_EMAILS", flag)

    user = await _signup(async_client, db_session)

    assert user.email_verified is verified
    assert user.sent is (not verified)  # type: ignore[attr-defined]
