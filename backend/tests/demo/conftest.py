"""Fixtures shared by the demo tests."""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.subscription_plan import SubscriptionPlan


@pytest.fixture(autouse=True)
async def enforce_foreign_keys(
    db_session: AsyncSession, free_subscription_plan: SubscriptionPlan
) -> AsyncIterator[None]:
    """SQLite ignores foreign keys unless asked. PostgreSQL always checks them."""
    sqlite = db_session.get_bind().dialect.name == "sqlite"
    await db_session.commit()
    if sqlite:
        await db_session.execute(text("PRAGMA foreign_keys=ON"))
        assert await db_session.scalar(text("PRAGMA foreign_keys")) == 1
        await db_session.commit()
    yield
    await db_session.rollback()
    if sqlite:
        await db_session.execute(text("PRAGMA foreign_keys=OFF"))
        await db_session.commit()
