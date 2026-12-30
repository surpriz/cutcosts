# Token vault: master key

Tokens that customers give us for other services (Slack, OpenAI...) are encrypted in three steps:

1. the **master key**, in a file on the server, encrypts one key per organization;
2. the **organization key**, stored encrypted in `organization_keys`, encrypts the tokens of that organization;
3. each **token**, in `service_tokens`, is bound to its organization, its service and its row. Copied elsewhere, it does not open.

The master key is never in the database, in `.env.prod`, in the repository or in `deployment/backup-full.sh`. It has nothing to do with `ENCRYPTION_KEY`, and there is no fallback on it. Code: `backend/app/vault/`.

## Create the key

Once per environment, with a different key each time. On the server, as root:

```bash
umask 077
mkdir -p /etc/cutcosts/vault            # /etc/cutcosts/vault-staging for staging
printf 'k%s-%s:%s\n' "$(date +%Y%m%d)" "$(openssl rand -hex 3)" "$(openssl rand -base64 32)" \
  > /etc/cutcosts/vault/master.keys
```

The file must be owned by root with mode 600: otherwise the vault refuses it. Copy its content to the password manager **now**, not next to the backups. No restart is needed: the file is read at each use.

Check:

```bash
docker exec cloudwaste_backend python scripts/vault_keys.py status
```

Without a valid file the application runs, but adding, replacing and using a token answer 503. Revoking still works.

## Open a service

Set `ENABLED_TOKEN_SERVICES` (for example `slack,openai`) in the environment file and deploy. Only open a service once something uses its token, and update the /security page the same day.

## Change the master key

After a doubt about the server, or once a year:

1. add a new line **at the end** of the file, keeping the old one: `docker exec cloudwaste_backend python scripts/vault_keys.py new-key` prints it. The last line is the one that encrypts;
2. `docker exec cloudwaste_backend python scripts/vault_keys.py rewrap`;
3. `status` must show 0 organization on the old key: remove its line, and update the password manager. Keep the old key there as long as backups made before the change exist.

If someone may have read the key, this is not enough: they could have decrypted the tokens. Ask the customers to revoke them at the provider.

## Lost key

Put the copy back. Without a copy the tokens are lost: create a new key, then `vault_keys.py drop-unreadable` says how many organizations are concerned and `--yes` erases their unreadable tokens. They have to enter them again.

## Use a token in the code

```python
token = await use_token(db, organization.id, TokenService.OPENAI, actor="system:usage", purpose="daily usage")
```

It returns a `SecretStr`. The use is written to the audit trail and committed, in its own transaction, before the token is decrypted. Call `get_secret_value()` only in the request to the service, and never log the URL or the error of an HTTP client when the token is part of the URL (Teams webhooks).

A service with several secrets gives each one a `slot`. Slack and Teams use the id of the channel for its webhook address, and `workspace:<id>` for the token of a Slack workspace (`app/notifications/chat.py`). They are not managed by `/service-tokens`, which would skip their checks.

## What this does not protect

Root access to the server, or a full disk snapshot taken by the host, gives both the key and the database. Backups made before a token was revoked still hold it, encrypted.
