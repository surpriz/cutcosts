"""Envelope encryption: master key (file) -> organization key -> token.

AES-256-GCM everywhere. Each ciphertext is bound to what it belongs to through
the associated data: moved to another organization, service or row, it no
longer opens. This module knows nothing of the database.
"""

import base64
import binascii
import logging
import os
import re
import stat
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger(__name__)

KEY_BYTES = 32
NONCE_BYTES = 12
_KEY_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


class VaultError(Exception):
    """Base of the vault errors. Messages never contain a key or a token."""


class VaultUnavailableError(VaultError):
    """The master key file is missing, unreadable or invalid."""


class UnknownMasterKeyError(VaultError):
    """The organization key was wrapped by a master key that is not in the file."""


class VaultIntegrityError(VaultError):
    """The ciphertext was altered, or belongs to something else."""


def new_key() -> bytes:
    return AESGCM.generate_key(bit_length=KEY_BYTES * 8)


def _seal(key: bytes, plaintext: bytes, context: str) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, context.encode())


def _open(key: bytes, sealed: bytes, context: str) -> bytes:
    try:
        return AESGCM(key).decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], context.encode())
    except (InvalidTag, ValueError):
        # "from None": nothing about the inputs in the traceback.
        raise VaultIntegrityError("This ciphertext cannot be opened here.") from None


def _organization_key_context(organization_id: uuid.UUID) -> str:
    return f"cutcosts-vault:v1:organization-key:{organization_id}"


def _token_context(organization_id: uuid.UUID, service: str, token_id: uuid.UUID) -> str:
    return f"cutcosts-vault:v1:token:{organization_id}:{service}:{token_id}"


def seal_token(
    organization_key: bytes,
    token: str,
    *,
    organization_id: uuid.UUID,
    service: str,
    token_id: uuid.UUID,
) -> bytes:
    return _seal(
        organization_key, token.encode(), _token_context(organization_id, service, token_id)
    )


def open_token(
    organization_key: bytes,
    sealed: bytes,
    *,
    organization_id: uuid.UUID,
    service: str,
    token_id: uuid.UUID,
) -> str:
    context = _token_context(organization_id, service, token_id)
    return _open(organization_key, sealed, context).decode()


@dataclass(frozen=True)
class MasterKeyring:
    """The master keys of the file. The last line is the one that wraps."""

    keys: dict[str, bytes] = field(repr=False)
    current_id: str

    def wrap(self, organization_key: bytes, organization_id: uuid.UUID) -> bytes:
        return _seal(
            self.keys[self.current_id],
            organization_key,
            _organization_key_context(organization_id),
        )

    def unwrap(self, wrapped: bytes, master_key_id: str, organization_id: uuid.UUID) -> bytes:
        master_key = self.keys.get(master_key_id)
        if master_key is None:
            raise UnknownMasterKeyError(f"Master key {master_key_id} is not in the key file.")
        return _open(master_key, wrapped, _organization_key_context(organization_id))


def _parse(content: str) -> MasterKeyring:
    keys: dict[str, bytes] = {}
    current_id = ""
    for number, raw in enumerate(content.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key_id, _, encoded = line.partition(":")
        try:
            key = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            key = b""
        # The line number only: the line itself is a secret.
        if not _KEY_ID.match(key_id) or len(key) != KEY_BYTES or key_id in keys:
            raise VaultUnavailableError(f"Line {number} of the master key file is invalid.")
        keys[key_id] = key
        current_id = key_id
    if not keys:
        raise VaultUnavailableError("The master key file is empty.")
    return MasterKeyring(keys=keys, current_id=current_id)


def load_keyring(path: str) -> MasterKeyring:
    """Read the master keys. Read at each use: a new key needs no restart.

    There is no fallback on another key, and no key is ever created here.
    """
    file = Path(path)
    try:
        if stat.S_IMODE(file.stat().st_mode) & 0o077:
            raise VaultUnavailableError("The master key file must only be readable by its owner.")
        content = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        reason = type(exc).__name__
        raise VaultUnavailableError(f"The master key file cannot be read ({reason}).") from None
    return _parse(content)
