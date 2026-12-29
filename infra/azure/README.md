# Azure connection without a customer secret (V1-10)

Azure stays closed in production until the remaining checks at the end of this page are done. Staging has it open.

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

## Move an account that still uses a secret

Accounts connected before the freeze (`connection_method = legacy_keys`) keep the customer's application secret, encrypted. They move one by one, by their owner:

1. Cloud Accounts shows "Reconnect without a secret" on the account, once Azure is open.
2. The owner accepts the application and deploys the role, like for a new subscription. The account, its history and its corrected owners stay. It does not count against the plan.
3. Until the role is verified, scans go on with the old secret. A failed check changes nothing.
4. When the role is verified, the account switches and the secret is erased, in one transaction. The audit trail keeps `cloud_account.secret_removed`.
5. The screen then asks the owner to delete the old application secret in Microsoft Entra: older database backups still hold its encrypted copy.

Nothing moves without the customer: only an administrator of their tenant can accept. Accounts left:

```sql
SELECT provider, count(*) FROM cloud_accounts
WHERE connection_method = 'legacy_keys' GROUP BY provider;
```

Suggested calendar: write to the owners the day Azure opens, remind them after 30 days, then after 60 days turn off the accounts not moved and erase their secret. The last step is a decision for that day: it is not coded. Once no Azure account is left, remove the secret path of `azure_provider_args` and the Azure fields of the account form.

## Before opening Azure

Tested on staging against a real subscription on 28/12/2026:

| Check | Result |
| --- | --- |
| Consent with the `openid` scope alone, by an administrator with a personal Microsoft account | Works, on the page of the subscription's own tenant |
| Portal loads the filled template, creates the role and its assignment | Works in one deployment |
| Object id read from the token, code read back from the assignment | Works, account connected about a minute after the deployment |
| Scan of two regions on an almost empty subscription | 4 min 14 s, names the checks it leaves out |
| First finding after a scan request (29/12/2026, CutCosts role alone) | 3.7 s, the 20 checks in 14 s, none refused |
| Exclusions enforced (deployment history) | List comes back empty, reading one deployment is refused (403) |
| Role assignment removed | Next scan refused before any read, account in error |

Still to check before opening:

- a customer in **another tenant** than the CutCosts application (the test used the same one);
- a Log Analytics query and an image pull are refused. Only the deployment history was tried: the exclusions work the same way, but these two were not exercised;
- AZ-21 to AZ-28 tried on real resources, then the older checks that fail quietly are turned off (see the backlog).

Then set `ENABLED_PROVIDERS=aws,azure` in `.env.prod` and deploy: the production build reads the same value for the frontend. The /security page and the onboarding switch to their Azure texts by themselves.

Staging builds its frontend on GitHub: to show Azure there, set `ENABLED_PROVIDERS=aws,azure` in `.env.staging` **and** the GitHub variable `STAGING_ENABLED_PROVIDERS` to the same value, then run Deploy to Staging.
