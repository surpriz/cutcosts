"""Vault of third-party tokens (rule 7.3): encryption, tenants, keys, traces."""

import logging
import re
import uuid
from pathlib import Path

import pytest
from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.crud.user import delete_user
from app.domain.enums import TokenService
from app.models.organization import AuditLog, Organization
from app.models.vault import OrganizationKey, ServiceToken, VaultErasure
from app.services import audit
from app.vault import service
from app.vault.crypto import (
    UnknownMasterKeyError,
    VaultIntegrityError,
    VaultUnavailableError,
    load_keyring,
)
from app.vault.maintenance import drop_unreadable, master_keys_in_use, rewrap
from app.vault.service import (
    AlreadyConnectedError,
    InvalidTokenError,
    TokenNotFoundError,
    add_token,
    replace_token,
    revoke_token,
    use_token,
)
from tests.factories import Tenant, make_tenant
from tests.vault.conftest import key_line

TOKEN_A = "xoxb-token-of-organization-a-4f2a"
TOKEN_B = "xoxb-token-of-organization-b-9c1d"
SLACK = TokenService.SLACK
REPO = Path(__file__).resolve().parents[3]


async def give(db: AsyncSession, tenant: Tenant, token: str) -> ServiceToken:
    row = await add_token(
        db, tenant.organization.id, SLACK, SecretStr(token), user_id=tenant.user.id
    )
    await db.commit()
    return row


async def read(db: AsyncSession, tenant: Tenant) -> str:
    token = await use_token(db, tenant.organization.id, SLACK, actor="system:test", purpose="test")
    return token.get_secret_value()


async def replace(db: AsyncSession, tenant: Tenant, row: ServiceToken, token: str) -> None:
    await replace_token(
        db, tenant.organization.id, row.id, SecretStr(token), user_id=tenant.user.id
    )
    await db.commit()


async def key_of(db: AsyncSession, tenant: Tenant) -> OrganizationKey:
    row = await db.get(OrganizationKey, tenant.organization.id, populate_existing=True)
    assert row is not None
    return row


@pytest.fixture
async def a(db_session: AsyncSession, key_file: Path) -> Tenant:
    tenant = await make_tenant(db_session, "a@example.com")
    await db_session.commit()
    return tenant


@pytest.fixture
async def b(db_session: AsyncSession, key_file: Path) -> Tenant:
    tenant = await make_tenant(db_session, "b@example.com")
    await db_session.commit()
    return tenant


class TestTenants:
    """B gets a copy of everything the database knows about the token of A."""

    async def test_each_organization_reads_its_own_token(
        self, db_session: AsyncSession, a: Tenant, b: Tenant
    ) -> None:
        await give(db_session, a, TOKEN_A)
        await give(db_session, b, TOKEN_B)

        assert await read(db_session, a) == TOKEN_A
        assert await read(db_session, b) == TOKEN_B

    async def test_the_token_of_another_organization_does_not_exist(
        self, db_session: AsyncSession, a: Tenant, b: Tenant
    ) -> None:
        await give(db_session, a, TOKEN_A)

        with pytest.raises(TokenNotFoundError):
            await read(db_session, b)

    async def test_a_ciphertext_copied_into_the_row_of_b_does_not_open(
        self, db_session: AsyncSession, a: Tenant, b: Tenant
    ) -> None:
        row_a = await give(db_session, a, TOKEN_A)
        row_b = await give(db_session, b, TOKEN_B)
        row_b.ciphertext = row_a.ciphertext
        await db_session.commit()

        with pytest.raises(VaultIntegrityError):
            await read(db_session, b)

    async def test_the_whole_row_moved_to_b_does_not_open(
        self, db_session: AsyncSession, a: Tenant, b: Tenant
    ) -> None:
        row_a = await give(db_session, a, TOKEN_A)
        row_b = await give(db_session, b, TOKEN_B)
        await db_session.delete(row_b)
        await db_session.flush()
        row_a.organization_id = b.organization.id
        await db_session.commit()

        with pytest.raises(VaultIntegrityError):
            await read(db_session, b)

    async def test_the_key_of_a_moved_with_the_row_does_not_open(
        self, db_session: AsyncSession, a: Tenant, b: Tenant
    ) -> None:
        row = await give(db_session, a, TOKEN_A)
        key_a = await key_of(db_session, a)
        db_session.add(
            OrganizationKey(
                organization_id=b.organization.id,
                wrapped_key=key_a.wrapped_key,
                master_key_id=key_a.master_key_id,
            )
        )
        row.organization_id = b.organization.id
        await db_session.commit()

        with pytest.raises(VaultIntegrityError):
            await read(db_session, b)

    async def test_even_with_the_plain_key_of_a_the_token_stays_bound_to_a(
        self, db_session: AsyncSession, a: Tenant, b: Tenant
    ) -> None:
        """The binding of the token on its own, without the one of the key."""
        row = await give(db_session, a, TOKEN_A)
        key_a = await key_of(db_session, a)
        keys = service.keyring()
        plain = keys.unwrap(key_a.wrapped_key, key_a.master_key_id, a.organization.id)
        db_session.add(
            OrganizationKey(
                organization_id=b.organization.id,
                wrapped_key=keys.wrap(plain, b.organization.id),
                master_key_id=keys.current_id,
            )
        )
        row.organization_id = b.organization.id
        await db_session.commit()

        with pytest.raises(VaultIntegrityError):
            await read(db_session, b)

    async def test_b_cannot_replace_or_revoke_the_token_of_a(
        self, db_session: AsyncSession, a: Tenant, b: Tenant
    ) -> None:
        row = await give(db_session, a, TOKEN_A)

        with pytest.raises(TokenNotFoundError):
            await replace(db_session, b, row, TOKEN_B)
        with pytest.raises(TokenNotFoundError):
            await revoke_token(db_session, b.organization.id, row.id, user_id=b.user.id)
        assert await read(db_session, a) == TOKEN_A


class TestStorage:
    async def test_nothing_readable_is_stored(self, db_session: AsyncSession, a: Tenant) -> None:
        row = await give(db_session, a, TOKEN_A)
        key = await key_of(db_session, a)

        assert TOKEN_A.encode() not in row.ciphertext
        assert row.last_four == "4f2a"
        assert TOKEN_A not in repr(row)
        with pytest.raises(InvalidToken):
            Fernet(settings.ENCRYPTION_KEY.encode()).decrypt(row.ciphertext)
        plain = service.keyring().unwrap(key.wrapped_key, key.master_key_id, a.organization.id)
        assert plain not in key.wrapped_key

    async def test_one_token_per_service(self, db_session: AsyncSession, a: Tenant) -> None:
        await give(db_session, a, TOKEN_A)

        with pytest.raises(AlreadyConnectedError):
            await give(db_session, a, TOKEN_B)

    @pytest.mark.parametrize("value", ["", "short", "x" * 5000, "has a space " * 3, "é" * 20])
    async def test_what_cannot_be_a_token_is_refused(
        self, db_session: AsyncSession, a: Tenant, value: str
    ) -> None:
        with pytest.raises(InvalidTokenError):
            await give(db_session, a, value)

    async def test_replacing_overwrites_the_old_value(
        self, db_session: AsyncSession, a: Tenant
    ) -> None:
        row = await give(db_session, a, TOKEN_A)
        before = row.ciphertext

        await replace(db_session, a, row, f"  {TOKEN_B}\n")

        assert await read(db_session, a) == TOKEN_B
        assert row.last_four == "9c1d"
        assert row.ciphertext != before
        assert row.rotated_at is not None


class TestTraces:
    async def test_every_step_is_recorded_without_the_token(
        self, db_session: AsyncSession, a: Tenant, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        row = await give(db_session, a, TOKEN_A)
        await read(db_session, a)
        await replace(db_session, a, row, TOKEN_B)
        await revoke_token(db_session, a.organization.id, row.id, user_id=a.user.id)
        await db_session.commit()

        entries = (await db_session.execute(select(AuditLog))).scalars().all()
        assert sorted(entry.action for entry in entries) == [
            audit.SERVICE_TOKEN_ADDED,
            audit.SERVICE_TOKEN_REVOKED,
            audit.SERVICE_TOKEN_ROTATED,
            audit.SERVICE_TOKEN_USED,
        ]
        written = " ".join(f"{e.actor} {e.target} {e.details}" for e in entries) + caplog.text
        for token in (TOKEN_A, TOKEN_B):
            assert token not in written
        used = next(e for e in entries if e.action == audit.SERVICE_TOKEN_USED)
        assert used.actor == "system:test"
        assert used.details == {"service": "slack", "last_four": "4f2a", "purpose": "test"}
        with pytest.raises(TokenNotFoundError):
            await read(db_session, a)

    async def test_no_trace_no_token(
        self, db_session: AsyncSession, a: Tenant, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await give(db_session, a, TOKEN_A)

        async def broken(*args: object, **kwargs: object) -> None:
            raise RuntimeError("audit trail down")

        monkeypatch.setattr(audit, "record", broken)
        monkeypatch.setattr(service, "open_token", lambda *a, **k: pytest.fail("decrypted"))
        with pytest.raises(RuntimeError, match="audit trail down"):
            await read(db_session, a)

    async def test_a_use_needs_a_reason(self, db_session: AsyncSession, a: Tenant) -> None:
        await give(db_session, a, TOKEN_A)

        with pytest.raises(ValueError, match="purpose"):
            await use_token(db_session, a.organization.id, SLACK, actor="system:x", purpose=" ")

    async def test_the_returned_token_hides_itself(
        self, db_session: AsyncSession, a: Tenant
    ) -> None:
        await give(db_session, a, TOKEN_A)
        token = await use_token(
            db_session, a.organization.id, SLACK, actor="system:test", purpose="test"
        )

        assert TOKEN_A not in f"{token} {token!r}"


class TestDeletion:
    async def test_deleting_the_organization_erases_tokens_and_key(
        self, db_session: AsyncSession, a: Tenant, b: Tenant
    ) -> None:
        await give(db_session, a, TOKEN_A)
        await give(db_session, b, TOKEN_B)
        organization_id = a.organization.id

        await delete_user(db_session, a.user)

        assert await db_session.get(Organization, organization_id) is None
        tokens = (await db_session.execute(select(ServiceToken.organization_id))).scalars().all()
        keys = (await db_session.execute(select(OrganizationKey.organization_id))).scalars().all()
        assert tokens == keys == [b.organization.id]
        erasure = (await db_session.execute(select(VaultErasure))).scalar_one()
        assert (erasure.organization_id, erasure.token_count) == (organization_id, 1)
        assert await read(db_session, b) == TOKEN_B

    async def test_nothing_is_written_when_there_was_no_token(
        self, db_session: AsyncSession, a: Tenant
    ) -> None:
        await delete_user(db_session, a.user)

        assert (await db_session.execute(select(VaultErasure))).first() is None


class TestMasterKey:
    async def test_change_of_master_key(
        self, db_session: AsyncSession, a: Tenant, b: Tenant, key_file: Path
    ) -> None:
        await give(db_session, a, TOKEN_A)
        with key_file.open("a") as file:
            file.write(key_line("k2"))
        await give(db_session, b, TOKEN_B)  # straight under the new key
        assert await master_keys_in_use(db_session) == {"k1": 1, "k2": 1}

        assert await rewrap(db_session, service.keyring()) == 1
        await db_session.commit()

        assert await master_keys_in_use(db_session) == {"k2": 2}
        key_file.write_text(key_file.read_text().splitlines()[1])  # old key removed
        assert await read(db_session, a) == TOKEN_A
        assert await read(db_session, b) == TOKEN_B

    async def test_lost_master_key(
        self, db_session: AsyncSession, a: Tenant, b: Tenant, key_file: Path
    ) -> None:
        await give(db_session, a, TOKEN_A)
        key_file.write_text(key_line("k9"))
        await give(db_session, b, TOKEN_B)

        with pytest.raises(UnknownMasterKeyError):
            await read(db_session, a)
        assert await drop_unreadable(db_session, service.keyring()) == [a.organization.id]
        await db_session.commit()

        await give(db_session, a, TOKEN_A)
        assert await read(db_session, a) == TOKEN_A
        assert await read(db_session, b) == TOKEN_B

    @pytest.mark.parametrize(
        "content", ["", "# only a comment\n", "k1\n", "k1:c2hvcnQ=\n", "k1:not base64\n"]
    )
    def test_an_invalid_file_is_refused_without_showing_it(
        self, key_file: Path, content: str
    ) -> None:
        key_file.write_text(content)

        with pytest.raises(VaultUnavailableError) as refusal:
            load_keyring(str(key_file))
        if ":" in content:
            assert content.split(":")[1].strip() not in str(refusal.value)

    def test_a_file_others_can_read_is_refused(self, key_file: Path) -> None:
        key_file.chmod(0o644)

        with pytest.raises(VaultUnavailableError):
            load_keyring(str(key_file))

    async def test_no_file_no_fallback(
        self, db_session: AsyncSession, a: Tenant, key_file: Path
    ) -> None:
        row = await give(db_session, a, TOKEN_A)
        key_file.unlink()

        with pytest.raises(VaultUnavailableError):
            await read(db_session, a)
        with pytest.raises(VaultUnavailableError):
            await replace(db_session, a, row, TOKEN_B)
        await revoke_token(db_session, a.organization.id, row.id, user_id=a.user.id)

    def test_the_keyring_hides_itself(self, key_file: Path) -> None:
        keys = load_keyring(str(key_file))

        assert repr(keys.keys["k1"]) not in repr(keys)

    def test_unwrapping_for_another_organization_fails(self, key_file: Path) -> None:
        keys = load_keyring(str(key_file))
        wrapped = keys.wrap(b"x" * 32, uuid.uuid4())

        with pytest.raises(VaultIntegrityError):
            keys.unwrap(wrapped, "k1", uuid.uuid4())


@pytest.mark.skipif(not (REPO / "deployment").is_dir(), reason="needs the whole repository")
class TestDeployment:
    def test_the_backup_never_reads_the_master_key(self) -> None:
        script = (REPO / "deployment/backup-full.sh").read_text()

        assert not re.search(r"/etc/cutcosts|cutcosts-vault|master\.keys", script)
        assert not re.search(r"\b(cp|tar)\b.*\s/etc\b", script)

    @pytest.mark.parametrize(("stack", "folder"), [("prod", "vault"), ("staging", "vault-staging")])
    def test_only_the_api_and_the_worker_see_it(self, stack: str, folder: str) -> None:
        compose = (REPO / f"deployment/docker-compose.{stack}.yml").read_text()

        mount = f"- /etc/cutcosts/{folder}:/run/cutcosts-vault:ro"
        assert compose.count(mount) == compose.count("cutcosts-vault") == 2
        default = type(settings).model_fields["VAULT_MASTER_KEY_PATH"].default
        assert default.startswith("/run/cutcosts-vault/")
