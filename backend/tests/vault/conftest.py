"""A real master key file, for the tests that need the vault."""

import base64
import os
from pathlib import Path

import pytest

from app.core.config import settings


def key_line(key_id: str) -> str:
    return f"{key_id}:{base64.b64encode(os.urandom(32)).decode()}\n"


@pytest.fixture
def key_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "master.keys"
    path.write_text(key_line("k1"))
    path.chmod(0o600)
    monkeypatch.setattr(settings, "VAULT_MASTER_KEY_PATH", str(path))
    monkeypatch.setattr(settings, "ENABLED_TOKEN_SERVICES", "slack,teams,openai,anthropic")
    return path
