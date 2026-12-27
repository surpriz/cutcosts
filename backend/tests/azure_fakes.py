"""A pretend Microsoft: sign-in and the two ARM reads of the Azure connection."""

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote

import httpx
from jose import jwt

from app.providers.azure_session import CONNECTION_LABEL, role_id

SUBSCRIPTION = "11111111-2222-3333-4444-555555555555"
TENANT = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
PRINCIPAL = "99999999-8888-7777-6666-555555555555"

# Planted in every token CutCosts receives: none of it may reach the database.
TOKEN_MARKER = "MARKER-azure-access-token"


class FakeCredential:
    def __init__(self, tenant_id: str, principal_id: str = PRINCIPAL) -> None:
        self.tenant_id = tenant_id
        self.token = jwt.encode(
            {"tid": tenant_id, "oid": principal_id, "marker": TOKEN_MARKER}, "k", algorithm="HS256"
        )

    def get_token(self, *_scopes: str) -> Any:
        return SimpleNamespace(token=self.token, expires_on=0)


@dataclass
class FakeAzure:
    """What the customer has in their subscription."""

    tenant_id: str = TENANT
    subscription_status: int = 200
    anonymous_status: int = 401
    assignments: list[dict[str, Any]] = field(default_factory=list)
    next_link: str | None = None
    calls: list[str] = field(default_factory=list)

    def deploy(self, code: str, **overrides: Any) -> None:
        """What the ARM template creates."""
        scope = f"/subscriptions/{SUBSCRIPTION}"
        definitions = f"{scope}/providers/Microsoft.Authorization/roleDefinitions"
        self.assignments.append(
            {
                "principalId": PRINCIPAL,
                "scope": scope,
                "roleDefinitionId": f"{definitions}/{role_id(code)}",
                "description": CONNECTION_LABEL + code,
                **overrides,
            }
        )

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(unquote(str(request.url)))
        assert request.url.host == "management.azure.com"
        assert request.method == "GET"
        if "authorization" not in request.headers:
            # What Azure answers to anyone: the sign-in address of the owner tenant.
            if request.url.path != f"/subscriptions/{SUBSCRIPTION}":
                return httpx.Response(404, json={"error": {"code": "SubscriptionNotFound"}})
            address = f'Bearer authorization_uri="https://login.windows.net/{self.tenant_id}"'
            return httpx.Response(
                self.anonymous_status, headers={"www-authenticate": f'{address}, error="invalid"'}
            )
        if request.url.path.endswith("/roleAssignments"):
            body: dict[str, Any] = {"value": [{"properties": item} for item in self.assignments]}
            if self.next_link:
                body["nextLink"] = self.next_link
            return httpx.Response(200, json=body)
        return httpx.Response(
            self.subscription_status,
            json={"tenantId": self.tenant_id, "displayName": "Prod", "state": "Enabled"},
        )
