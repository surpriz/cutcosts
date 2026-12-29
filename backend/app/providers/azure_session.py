"""Build the credential used to scan a customer Azure subscription.

Two ways in:
- ``app_consent`` (V1-10): the customer accepts the CutCosts multi-tenant
  application and gives it a custom read-only role. CutCosts signs in with its
  own certificate. Nothing secret about the customer is stored.
- ``legacy_keys``: accounts connected before the freeze keep their encrypted
  service principal secret. No new account can use this path.

Every customer trusts the same application, so reaching a subscription proves
nothing about who declared it in CutCosts. The connection code does: CutCosts
generates it, the template writes it on the role assignment, and it is read back
when the account is verified and at the start of every scan.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import httpx
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import CertificateCredential, CredentialUnavailableError
from jose import JWTError, jwt  # type: ignore[import-untyped]

from app.core.config import settings
from app.core.security import credential_encryption
from app.domain.enums import ConnectionMethod

ROLE_TEMPLATE = Path(__file__).resolve().parents[1] / "assets/azure/cutcosts-readonly-role.json"
CONNECTION_LABEL = "CutCosts connection "

ARM_URL = "https://management.azure.com"
ARM_SCOPE = f"{ARM_URL}/.default"
LOGIN_URL = "https://login.microsoftonline.com"
PORTAL_URL = "https://portal.azure.com"
MAX_ASSIGNMENT_PAGES = 20

# Namespace of the custom role identifiers, one per connection code.
_ROLE_NAMESPACE = uuid.UUID("6a0b4f0e-6f0e-4b53-9a7e-2f4f0c1d9b11")


class AzureConnectionError(Exception):
    """CutCosts could not reach the subscription. May be temporary."""


class AzureAccessRefusedError(AzureConnectionError):
    """The subscription answered: this connection is not, or no longer, allowed."""


@dataclass(frozen=True)
class AzureTarget:
    """Everything needed to reach a subscription. Holds no secret."""

    subscription_id: str
    tenant_id: str
    principal_id: str
    connection_code: str


def is_configured() -> bool:
    return bool(settings.CUTCOSTS_AZURE_CLIENT_ID and settings.CUTCOSTS_AZURE_CERTIFICATE_PATH)


def app_credential(tenant_id: str) -> CertificateCredential:
    """CutCosts' own identity in the customer tenant. Tokens stay in memory."""
    if not is_configured():
        raise AzureConnectionError("The CutCosts Azure application is not configured")
    try:
        return CertificateCredential(
            tenant_id=tenant_id,
            client_id=settings.CUTCOSTS_AZURE_CLIENT_ID,
            certificate_path=settings.CUTCOSTS_AZURE_CERTIFICATE_PATH,
        )
    except (OSError, ValueError) as exc:
        # The original message can quote the file: never pass it on.
        raise AzureConnectionError("The CutCosts Azure certificate cannot be read") from exc


async def _arm_token(credential: Any) -> str:
    try:
        token = await asyncio.to_thread(credential.get_token, ARM_SCOPE)
    except (ClientAuthenticationError, CredentialUnavailableError) as exc:
        code = re.search(r"AADSTS\d+", str(exc))
        raise AzureConnectionError(
            f"Microsoft refused the sign-in ({code.group(0) if code else 'no code'})"
        ) from exc
    return str(token.token)


async def tenant_of_subscription(subscription_id: str) -> str:
    """Tenant of a subscription, from the sign-in address Azure gives to anyone.

    The consent page must be the one of that tenant: the shared address refuses
    the administrators who sign in with a personal Microsoft account.
    """
    url = f"{ARM_URL}/subscriptions/{subscription_id}?api-version=2022-12-01"
    async with httpx.AsyncClient(timeout=30) as client:
        try:
            response = await client.get(url)
        except httpx.HTTPError as exc:
            raise AzureConnectionError(f"Azure did not answer ({type(exc).__name__})") from exc
    if response.status_code == 404:
        raise AzureAccessRefusedError("Azure does not know this subscription")
    found = re.search(
        r'authorization_uri="https://login\.[a-z.]+/([0-9a-f-]{36})"',
        response.headers.get("www-authenticate", ""),
        re.IGNORECASE,
    )
    if response.status_code != 401 or found is None:
        raise AzureConnectionError("Azure did not say which tenant owns this subscription")
    return found.group(1).lower()


async def principal_in_tenant(tenant_id: str) -> str:
    """Object id of the CutCosts application in the customer tenant.

    Read from CutCosts' own token, received straight from Microsoft over TLS.
    """
    token = await _arm_token(app_credential(tenant_id))
    try:
        claims = jwt.get_unverified_claims(token)
        principal_id = str(uuid.UUID(str(claims["oid"])))
        token_tenant = str(claims["tid"]).lower()
    except (JWTError, KeyError, ValueError) as exc:
        raise AzureConnectionError("Microsoft returned an unexpected token") from exc
    if token_tenant != tenant_id.lower():
        raise AzureConnectionError("Microsoft returned a token for another tenant")
    return principal_id


async def _arm_get(client: httpx.AsyncClient, url: str, token: str) -> dict[str, Any]:
    try:
        response = await client.get(url, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise AzureConnectionError(f"Azure did not answer ({type(exc).__name__})") from exc
    if response.status_code in (403, 404):
        raise AzureAccessRefusedError(
            "CutCosts has no access to this subscription. The role is missing or was removed"
        )
    if response.status_code != 200:
        raise AzureConnectionError(f"Azure answered with an error ({response.status_code})")
    try:
        body = response.json()
    except ValueError as exc:
        raise AzureConnectionError("Azure returned an unreadable answer") from exc
    if not isinstance(body, dict):
        raise AzureConnectionError("Azure returned an unreadable answer")
    return body


async def _role_assignments(
    client: httpx.AsyncClient, target: AzureTarget, token: str
) -> list[dict[str, Any]]:
    query = urlencode(
        {"api-version": "2022-04-01", "$filter": f"principalId eq '{target.principal_id}'"}
    )
    url: str | None = (
        f"{ARM_URL}/subscriptions/{target.subscription_id}"
        f"/providers/Microsoft.Authorization/roleAssignments?{query}"
    )
    assignments: list[dict[str, Any]] = []
    for _ in range(MAX_ASSIGNMENT_PAGES):
        if url is None:
            break
        page = await _arm_get(client, url, token)
        assignments.extend(item.get("properties") or {} for item in page.get("value") or [])
        url = page.get("nextLink") or None
        # The token must never follow a link outside Azure.
        parts = urlsplit(url) if url else None
        if parts and (parts.scheme, parts.netloc) != ("https", urlsplit(ARM_URL).netloc):
            raise AzureConnectionError("Azure returned an unexpected link")
    return assignments


def _is_our_assignment(properties: dict[str, Any], target: AzureTarget) -> bool:
    scope = f"/subscriptions/{target.subscription_id}"
    role = f"{scope}/providers/Microsoft.Authorization/roleDefinitions/"
    role += role_id(target.connection_code)
    return (
        str(properties.get("principalId", "")).lower() == target.principal_id.lower()
        and str(properties.get("scope", "")).lower() == scope.lower()
        and str(properties.get("roleDefinitionId", "")).lower() == role.lower()
        and properties.get("description") == CONNECTION_LABEL + target.connection_code
    )


async def verify_access(target: AzureTarget, credential: Any | None = None) -> dict[str, str]:
    """Check that this subscription was given to this CutCosts account."""
    token = await _arm_token(credential or app_credential(target.tenant_id))
    async with httpx.AsyncClient(timeout=30) as client:
        subscription = await _arm_get(
            client,
            f"{ARM_URL}/subscriptions/{target.subscription_id}?api-version=2022-12-01",
            token,
        )
        if str(subscription.get("tenantId", "")).lower() != target.tenant_id.lower():
            raise AzureAccessRefusedError("The subscription belongs to another tenant")
        assignments = await _role_assignments(client, target, token)
    if not any(_is_our_assignment(item, target) for item in assignments):
        raise AzureAccessRefusedError(
            "The CutCosts role on this subscription does not carry the code of this account"
        )
    return {
        "subscription_id": target.subscription_id,
        "subscription_name": str(subscription.get("displayName", "")),
        "tenant_id": target.tenant_id,
        "state": str(subscription.get("state", "")),
    }


def azure_target_for(account: Any) -> AzureTarget:
    if not (account.azure_tenant_id and account.azure_principal_id and account.external_id):
        raise AzureConnectionError("This account has not accepted the CutCosts application yet")
    return AzureTarget(
        subscription_id=account.account_identifier,
        tenant_id=account.azure_tenant_id,
        principal_id=account.azure_principal_id,
        connection_code=account.external_id,
    )


async def azure_provider_args(account: Any) -> dict[str, Any]:
    """Connection arguments of ``AzureProvider`` for a stored account.

    An account connected by consent is checked again here, before any read.
    """
    if account.connection_method == ConnectionMethod.APP_CONSENT.value:
        target = azure_target_for(account)
        credential = app_credential(target.tenant_id)
        await verify_access(target, credential)
        return {
            "tenant_id": target.tenant_id,
            "client_id": settings.CUTCOSTS_AZURE_CLIENT_ID,
            "client_secret": "",
            "subscription_id": target.subscription_id,
            "credential": credential,
        }

    if not account.credentials_encrypted:
        raise AzureConnectionError("This account has no usable connection")
    stored = json.loads(credential_encryption.decrypt(account.credentials_encrypted))
    return {
        key: stored[key] for key in ("tenant_id", "client_id", "client_secret", "subscription_id")
    }


# --- What the customer deploys ----------------------------------------------


def role_id(connection_code: str) -> str:
    """Identifier of the custom role of a connection. Always the same for a code."""
    return str(uuid.uuid5(_ROLE_NAMESPACE, connection_code))


@lru_cache(maxsize=1)
def _template() -> dict[str, Any]:
    template: dict[str, Any] = json.loads(ROLE_TEMPLATE.read_text(encoding="utf-8"))
    return template


def filled_template(target_principal_id: str, connection_code: str) -> dict[str, Any]:
    """The role template with the values of one account as defaults."""
    template = deepcopy(_template())
    values = {
        "principalId": target_principal_id,
        "connectionCode": connection_code,
        "roleId": role_id(connection_code),
    }
    for name, value in values.items():
        template["parameters"][name]["defaultValue"] = value
    return template


def consent_redirect_uri() -> str:
    return f"{settings.FRONTEND_URL.rstrip('/')}/dashboard/accounts/azure"


def consent_url(tenant_id: str, state: str) -> str:
    query = urlencode(
        {
            "client_id": settings.CUTCOSTS_AZURE_CLIENT_ID,
            "scope": "openid",
            "redirect_uri": consent_redirect_uri(),
            "state": state,
        }
    )
    return f"{LOGIN_URL}/{tenant_id}/v2.0/adminconsent?{query}"


def deploy_url(template_token: str) -> str:
    """Azure portal link that opens the filled template."""
    base = (settings.CUTCOSTS_API_URL or settings.FRONTEND_URL).rstrip("/")
    template = f"{base}/api/v1/azure/role-template/{template_token}.json"
    return f"{PORTAL_URL}/#create/Microsoft.Template/uri/{quote(template, safe='')}"
