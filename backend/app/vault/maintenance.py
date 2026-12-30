"""Change of master key, and the way out when a master key is lost."""

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.tenancy import scoped
from app.models.vault import OrganizationKey, ServiceToken
from app.services import audit
from app.vault.crypto import MasterKeyring

VAULT_ACTOR = "system:vault"


async def rewrap(db: AsyncSession, keys: MasterKeyring) -> int:
    """Wrap every organization key with the current master key. Does not commit.

    Tokens are untouched: the organization keys stay the same. All or nothing:
    one key that does not open stops everything.
    """
    result = await db.execute(
        select(OrganizationKey)
        .where(OrganizationKey.master_key_id != keys.current_id)
        .order_by(OrganizationKey.organization_id)
        .with_for_update()
    )
    rows = result.scalars().all()
    for row in rows:
        key = keys.unwrap(row.wrapped_key, row.master_key_id, row.organization_id)
        row.wrapped_key = keys.wrap(key, row.organization_id)
        row.master_key_id = keys.current_id
    await db.flush()
    return len(rows)


async def master_keys_in_use(db: AsyncSession) -> dict[str, int]:
    """Number of organizations per master key: a key absent from here can go."""
    result = await db.execute(
        select(OrganizationKey.master_key_id, func.count()).group_by(OrganizationKey.master_key_id)
    )
    return dict(result.tuples().all())


async def drop_unreadable(db: AsyncSession, keys: MasterKeyring) -> list[uuid.UUID]:
    """Erase what a lost master key made unreadable. Does not commit.

    The customers concerned have to enter their tokens again.
    """
    result = await db.execute(
        select(OrganizationKey.organization_id)
        .where(OrganizationKey.master_key_id.not_in(list(keys.keys)))
        .with_for_update()
    )
    organization_ids = list(result.scalars().all())
    for organization_id in organization_ids:
        tokens = await db.execute(scoped(select(ServiceToken), ServiceToken, organization_id))
        for token in tokens.scalars().all():
            await audit.record(
                db,
                organization_id=organization_id,
                actor=VAULT_ACTOR,
                action=audit.SERVICE_TOKEN_REVOKED,
                target=str(token.id),
                details={"service": token.service, "reason": "master key lost"},
            )
            await db.delete(token)
        await db.execute(
            delete(OrganizationKey).where(OrganizationKey.organization_id == organization_id)
        )
    await db.flush()
    return organization_ids
