"""Store, use, replace, revoke and erase third-party tokens.

``add``, ``replace``, ``revoke`` and ``erase_organization`` work in the
caller's transaction and never commit. ``use_token`` commits on its own: the
trace of a use must exist before the token does, whatever the caller does next.
"""

import uuid
from collections.abc import Sequence

from pydantic import SecretStr
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.tenancy import scoped
from app.domain.enums import TokenService
from app.domain.findings_service import utcnow
from app.models.organization import Organization
from app.models.vault import OrganizationKey, ServiceToken, VaultErasure
from app.services import audit
from app.vault.crypto import (
    MasterKeyring,
    VaultError,
    load_keyring,
    new_key,
    open_token,
    seal_token,
)

# Long enough for the last four characters to say nothing useful.
MIN_TOKEN_LENGTH = 16
MAX_TOKEN_LENGTH = 4096


class InvalidTokenError(VaultError):
    """Not something that can be a token: too short, too long, spaces inside."""


class AlreadyConnectedError(VaultError):
    """The organization already has a token for this service and slot: replace it."""


class TokenNotFoundError(VaultError):
    """No token of this organization for this service."""


def keyring() -> MasterKeyring:
    return load_keyring(settings.VAULT_MASTER_KEY_PATH)


def _clean(token: SecretStr) -> str:
    value = token.get_secret_value().strip()
    printable = value.isascii() and value.isprintable() and " " not in value
    if not printable or not MIN_TOKEN_LENGTH <= len(value) <= MAX_TOKEN_LENGTH:
        raise InvalidTokenError("invalid_token")
    return value


async def _lock_organization(db: AsyncSession, organization_id: uuid.UUID) -> None:
    """One write at a time per organization: no double key, no double token."""
    await db.execute(
        select(Organization.id).where(Organization.id == organization_id).with_for_update()
    )


async def _organization_key(
    db: AsyncSession, keys: MasterKeyring, organization_id: uuid.UUID, *, create: bool = False
) -> bytes:
    statement = select(OrganizationKey).execution_options(populate_existing=True)
    result = await db.execute(scoped(statement, OrganizationKey, organization_id))
    row = result.scalar_one_or_none()
    if row is not None:
        return keys.unwrap(row.wrapped_key, row.master_key_id, organization_id)
    if not create:
        raise TokenNotFoundError("not_found")
    key = new_key()
    db.add(
        OrganizationKey(
            organization_id=organization_id,
            wrapped_key=keys.wrap(key, organization_id),
            master_key_id=keys.current_id,
        )
    )
    await db.flush()
    return key


async def list_tokens(db: AsyncSession, organization_id: uuid.UUID) -> Sequence[ServiceToken]:
    result = await db.execute(
        scoped(select(ServiceToken), ServiceToken, organization_id).order_by(
            ServiceToken.service, ServiceToken.slot
        )
    )
    return result.scalars().all()


async def add_token(
    db: AsyncSession,
    organization_id: uuid.UUID,
    service: TokenService,
    token: SecretStr,
    *,
    user_id: uuid.UUID,
    slot: str = "",
) -> ServiceToken:
    value = _clean(token)
    keys = keyring()
    await _lock_organization(db, organization_id)
    existing = await db.execute(
        scoped(select(ServiceToken.id), ServiceToken, organization_id).where(
            ServiceToken.service == service.value, ServiceToken.slot == slot
        )
    )
    if existing.first() is not None:
        raise AlreadyConnectedError("already_connected")

    organization_key = await _organization_key(db, keys, organization_id, create=True)
    token_id = uuid.uuid4()
    row = ServiceToken(
        id=token_id,
        organization_id=organization_id,
        service=service.value,
        slot=slot,
        ciphertext=seal_token(
            organization_key,
            value,
            organization_id=organization_id,
            service=service.value,
            token_id=token_id,
        ),
        last_four=value[-4:],
        created_by=user_id,
        created_at=utcnow(),
    )
    db.add(row)
    await db.flush()
    await _record(db, row, audit.SERVICE_TOKEN_ADDED, str(user_id))
    return row


async def _locked_token(
    db: AsyncSession, organization_id: uuid.UUID, token_id: uuid.UUID
) -> ServiceToken:
    """The row as it is once every other write of the organization is over."""
    await _lock_organization(db, organization_id)
    statement = (
        select(ServiceToken)
        .where(ServiceToken.id == token_id)
        .execution_options(populate_existing=True)
    )
    result = await db.execute(scoped(statement, ServiceToken, organization_id))
    row: ServiceToken | None = result.scalar_one_or_none()
    if row is None:
        raise TokenNotFoundError("not_found")
    return row


async def replace_token(
    db: AsyncSession,
    organization_id: uuid.UUID,
    token_id: uuid.UUID,
    token: SecretStr,
    *,
    user_id: uuid.UUID,
) -> ServiceToken:
    """Rotation: the old value is overwritten, it cannot be read any more."""
    value = _clean(token)
    keys = keyring()
    row = await _locked_token(db, organization_id, token_id)
    organization_key = await _organization_key(db, keys, organization_id)
    row.ciphertext = seal_token(
        organization_key,
        value,
        organization_id=organization_id,
        service=row.service,
        token_id=row.id,
    )
    row.last_four = value[-4:]
    row.rotated_at = utcnow()
    await db.flush()
    await _record(db, row, audit.SERVICE_TOKEN_ROTATED, str(user_id))
    return row


async def find_token(
    db: AsyncSession, organization_id: uuid.UUID, service: TokenService, slot: str
) -> ServiceToken | None:
    result = await db.execute(
        scoped(select(ServiceToken), ServiceToken, organization_id).where(
            ServiceToken.service == service.value, ServiceToken.slot == slot
        )
    )
    row: ServiceToken | None = result.scalar_one_or_none()
    return row


async def revoke_token(
    db: AsyncSession, organization_id: uuid.UUID, token_id: uuid.UUID, *, user_id: uuid.UUID
) -> None:
    """Erase the token. Works without the master key and on a free plan."""
    row = await _locked_token(db, organization_id, token_id)
    await _record(db, row, audit.SERVICE_TOKEN_REVOKED, str(user_id))
    await db.delete(row)
    await db.flush()


async def use_token(
    db: AsyncSession,
    organization_id: uuid.UUID,
    service: TokenService,
    *,
    actor: str,
    purpose: str,
    slot: str = "",
) -> SecretStr:
    """The token, for one call to the service. Do not keep it or log it.

    Runs in its own transaction, so it neither commits nor depends on the
    caller's one. The use is recorded and committed before decryption: when the
    trace cannot be written, no token comes out.

    Raises:
        VaultUnavailableError: no usable master key file.
        TokenNotFoundError: never given, or revoked.
        VaultError: the token cannot be opened (unknown master key, altered row).
    """
    if not actor.strip() or not purpose.strip():
        raise ValueError("actor and purpose are required to use a token")
    keys = keyring()
    async with AsyncSession(db.bind, expire_on_commit=False) as own:
        result = await own.execute(
            update(ServiceToken)
            .where(
                ServiceToken.organization_id == organization_id,
                ServiceToken.service == service.value,
                ServiceToken.slot == slot,
            )
            .values(last_used_at=utcnow())
            .returning(ServiceToken)
            .execution_options(synchronize_session=False)
        )
        row = result.scalar_one_or_none()
        if row is None:
            raise TokenNotFoundError("not_found")
        await _record(own, row, audit.SERVICE_TOKEN_USED, actor, purpose=purpose)
        await own.commit()
        organization_key = await _organization_key(own, keys, organization_id)
        return SecretStr(
            open_token(
                organization_key,
                row.ciphertext,
                # The organization that asks, not the one written on the row.
                organization_id=organization_id,
                service=service.value,
                token_id=row.id,
            )
        )


async def erase_organization(db: AsyncSession, organization_id: uuid.UUID) -> int:
    """Erase the tokens and the key of an organization about to be deleted."""
    count: int = (
        await db.execute(scoped(select(func.count(ServiceToken.id)), ServiceToken, organization_id))
    ).scalar_one()
    await db.execute(delete(ServiceToken).where(ServiceToken.organization_id == organization_id))
    await db.execute(
        delete(OrganizationKey).where(OrganizationKey.organization_id == organization_id)
    )
    if count:
        db.add(VaultErasure(organization_id=organization_id, token_count=count))
        await db.flush()
    return count


async def _record(
    db: AsyncSession, row: ServiceToken, action: str, actor: str, *, purpose: str | None = None
) -> None:
    details = {"service": row.service, "last_four": row.last_four}
    if purpose is not None:
        details["purpose"] = purpose
    await audit.record(
        db,
        organization_id=row.organization_id,
        actor=actor,
        action=action,
        target=str(row.id),
        details=details,
    )
