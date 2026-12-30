"""Master key of the token vault (infra/vault/README.md).

    python scripts/vault_keys.py new-key          # print a line for the key file
    python scripts/vault_keys.py status           # which master keys are in use
    python scripts/vault_keys.py rewrap           # move everything to the last key
    python scripts/vault_keys.py drop-unreadable --yes   # after a lost key only
"""

import argparse
import asyncio
import base64
import secrets
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def new_key_line() -> str:
    key_id = f"k{datetime.utcnow():%Y%m%d}-{secrets.token_hex(3)}"
    return f"{key_id}:{base64.b64encode(secrets.token_bytes(32)).decode()}"


async def run(command: str, confirmed: bool) -> int:
    from app.core.database import AsyncSessionLocal, engine
    from app.vault.crypto import VaultError
    from app.vault.maintenance import drop_unreadable, master_keys_in_use, rewrap
    from app.vault.service import keyring

    try:
        keys = keyring()
        async with AsyncSessionLocal() as db:
            if command == "rewrap":
                print(f"{await rewrap(db, keys)} organization key(s) moved to {keys.current_id}.")
            elif command == "drop-unreadable":
                dropped = await drop_unreadable(db, keys)
                if not confirmed:
                    await db.rollback()
                    print(f"{len(dropped)} organization(s) would lose their tokens. Add --yes.")
                    return 1
                print(f"Tokens erased for {len(dropped)} organization(s).")
            await db.commit()
            in_use = await master_keys_in_use(db)
        for key_id in sorted({*keys.keys, *in_use}):
            state = "current" if key_id == keys.current_id else "old"
            if key_id not in keys.keys:
                state = "MISSING FROM THE FILE"
            print(f"{key_id}: {in_use.get(key_id, 0)} organization(s), {state}")
    except VaultError as exc:
        print(f"Nothing changed: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Master key of the token vault")
    parser.add_argument("command", choices=["new-key", "status", "rewrap", "drop-unreadable"])
    parser.add_argument("--yes", action="store_true", help="confirm drop-unreadable")
    args = parser.parse_args()
    if args.command == "new-key":
        print(new_key_line())
        return 0
    return asyncio.run(run(args.command, args.yes))


if __name__ == "__main__":
    sys.exit(main())
