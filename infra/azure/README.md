# Azure connection without a customer secret (V1-10)

Azure stays closed in `ENABLED_PROVIDERS` until the checks at the end of this page are done.

## How it works

CutCosts owns one multi-tenant application. The customer accepts it, then deploys `backend/app/assets/azure/cutcosts-readonly-role.json`: one custom role, assigned to that application on one subscription. CutCosts signs in with its own certificate.

Every customer trusts the same application, so each account has a **connection code**. The template writes it on the role assignment. CutCosts reads it back when the account is verified and at the start of every scan, and stops if it does not match.

The template lives under `backend/` because the backend image serves it, filled in, to the Azure portal.

## What the role grants

`*/read`, no data action, minus the operations listed in `notActions`: logs, keys, connection strings, images, scripts, deployment values. Never assign Reader, Security Reader or Cost Management Reader next to it: permissions add up, and they would give those reads back.

`*/read` also covers the read operations Microsoft adds later. **Review the exclusions every quarter** against the [official list](https://learn.microsoft.com/azure/role-based-access-control/resource-provider-operations) (last review: 27/12/2026). That page lists names Azure does not know, and one unknown name makes the whole deployment fail: always run `backend/scripts/check_azure_role_exclusions.py` against the live list (the command is at the top of the script). After any change:

```bash
cd backend && python scripts/sync_azure_role_permissions.py
pytest tests/core/test_azure_role_template.py
```

A new exclusion may need a category in `frontend/src/lib/security/azure-transparency.ts` (a test says so). Customers keep the role they deployed until they deploy the template again.

## Set up the application (once per environment)

In the CutCosts Microsoft Entra tenant:

1. App registrations, New registration. Accounts in any organizational directory (multi-tenant).
2. Redirect URI, type Web: `https://cutcosts.tech/dashboard/accounts/azure`. Use a separate application for staging.
3. API permissions: remove everything. The access comes from the role, not from here.
4. Create the certificate on a trusted machine:

   ```bash
   openssl req -x509 -newkey rsa:3072 -sha256 -days 120 -nodes \
     -subj "/CN=cutcosts-azure" -keyout key.pem -out cert.pem
   cat key.pem cert.pem > cutcosts-azure.pem && chmod 600 cutcosts-azure.pem
   ```

5. Certificates & secrets: upload `cert.pem` only. Never create a client secret.
6. Copy `cutcosts-azure.pem` to the server: `/etc/cutcosts/azure-staging/` for staging, `/etc/cutcosts/azure/` for production (owner root, mode 600). The backend and worker containers see that folder, read-only, as `/run/cutcosts-azure/`. Then delete `key.pem` and the local copy.
7. Set `CUTCOSTS_AZURE_CLIENT_ID` and `CUTCOSTS_AZURE_CERTIFICATE_PATH=/run/cutcosts-azure/cutcosts-azure.pem`.
8. Before opening to the public: publisher verification, so that the consent page shows a verified name.

## Rotate the certificate (every 90 days)

Upload the new certificate next to the old one, replace the file on the server, restart the containers, check one account with `POST /accounts/{id}/validate`, then remove the old certificate from the application.

## If the certificate leaks

It opens every connected subscription, read-only.

1. **Deactivate the application** (App registrations, Deactivate). No new token in any tenant. Every Azure scan stops.
2. Tokens already issued stay valid 60 to 90 minutes: nothing revokes them.
3. Remove the leaked certificate, upload a new one, replace the file.
4. Review the sign-ins of the application, and tell the customers concerned.
5. Reactivate.

## Before opening Azure

Nothing here has run against a real tenant yet. With a CutCosts tenant and a second tenant holding a test subscription, check that:

- the consent page (opened on the tenant of the subscription, found from the public sign-in address Azure returns) works with the `openid` scope alone and creates the application in the customer tenant;
- the sign-in token holds the object id of the application (`oid`);
- the portal loads the filled template (CORS) and creates the role and its assignment in one deployment;
- `description` comes back on the role assignment;
- the scanner works with this role, while a Log Analytics query and an image pull are refused;
- how long access takes to start after the deployment, and to stop after the role is removed.

Then: rewrite `security.connection` in the messages (it still says that Azure connects with a secret), and set `ENABLED_PROVIDERS=aws,azure` in `.env.prod`. The production build reads the same value for the frontend.

Staging builds its frontend on GitHub: to show Azure there, set `ENABLED_PROVIDERS=aws,azure` in `.env.staging` **and** the GitHub variable `STAGING_ENABLED_PROVIDERS` to the same value, then run Deploy to Staging.
