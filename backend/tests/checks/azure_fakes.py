"""A pretend Azure Resource Manager: canned answers per path.

Tests describe what Azure answers. Anything not described fails the test, so a
control cannot silently call an API the test did not expect.
"""

import uuid
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote

import httpx

from app.checks.azure.client import AzureSession
from app.checks.engine import CheckContext
from app.providers.base import OrphanResourceData

SUBSCRIPTION = "11111111-2222-3333-4444-555555555555"
SCOPE = f"/subscriptions/{SUBSCRIPTION}"
GROUP = f"{SCOPE}/resourceGroups/rg-app"
TOKEN = "fake-azure-token"

Answer = httpx.Response | dict[str, Any] | list[Any]
Handler = Answer | Callable[[httpx.Request], Answer]


def error(status: int, code: str, **headers: str) -> httpx.Response:
    body = {"error": {"code": code, "message": "SENSITIVE detail"}}
    return httpx.Response(status, json=body, headers=headers)


class FakeAzure:
    """``on(path, answer)``: a list is served as ``{"value": [...]}``."""

    def __init__(self) -> None:
        self._routes: dict[str, Handler] = {}
        self.requests: list[httpx.Request] = []
        self.waits: list[float] = []
        self.on(f"{SCOPE}/providers/Microsoft.CostManagement/query", bill({}))

    def on(self, path: str, answer: Handler) -> "FakeAzure":
        self._routes[path.lower()] = answer
        return self

    def provide(self, path: str, answer: Handler) -> "FakeAzure":
        return self.on(f"{SCOPE}/providers/{path}", answer)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == "prices.azure.com":
            assert "authorization" not in request.headers, "the token must stay with Azure"
            key = "prices"
        else:
            assert request.url.host == "management.azure.com"
            assert request.headers["authorization"] == f"Bearer {TOKEN}"
            assert request.method == "GET" or request.url.path.endswith("CostManagement/query")
            assert "api-version" in request.url.params
            key = unquote(request.url.path).lower()
        if key not in self._routes:
            raise AssertionError(f"Unexpected Azure call: {request.method} {request.url}")
        answer = self._routes[key]
        if callable(answer):
            answer = answer(request)
        if isinstance(answer, httpx.Response):
            return answer
        return httpx.Response(200, json={"value": answer} if isinstance(answer, list) else answer)

    def count(self, suffix: str) -> int:
        return sum(r.url.path.lower().endswith(suffix.lower()) for r in self.requests)

    async def _sleep(self, seconds: float) -> None:
        self.waits.append(seconds)

    def session(self, **overrides: Any) -> AzureSession:
        credential = SimpleNamespace(get_token=lambda *_: SimpleNamespace(token=TOKEN))
        values: dict[str, Any] = {
            "credential": credential,
            "subscription_id": SUBSCRIPTION,
            "transport": httpx.MockTransport(self.handle),
            "sleep": self._sleep,
        }
        return AzureSession(**{**values, **overrides})

    def context(self, **overrides: Any) -> CheckContext:
        return CheckContext(
            organization_id=uuid.uuid4(),
            cloud_account_id=uuid.uuid4(),
            provider="azure",
            account_identifier=SUBSCRIPTION,
            account_name="acme-prod",
            billing_currency="EUR",
            session=self.session(**overrides),
        )


def bill(amounts: dict[str, float], currency: str = "EUR") -> dict[str, Any]:
    """Cost Management answer: cost of each resource over the period."""
    return {
        "properties": {
            "nextLink": None,
            "columns": [{"name": "Cost"}, {"name": "ResourceId"}, {"name": "Currency"}],
            "rows": [[amount, rid.lower(), currency] for rid, amount in amounts.items()],
        }
    }


def resource(
    kind: str, name: str, /, location: str = "westeurope", **fields: Any
) -> dict[str, Any]:
    """``fields`` are the Azure ``properties``, except sku, tags and managedBy."""
    top = {key: fields.pop(key) for key in ("sku", "tags", "managedBy") if key in fields}
    group = fields.pop("group", "rg-app")
    return {
        "id": f"{SCOPE}/resourceGroups/{group}/providers/{kind}/{name}",
        "name": name,
        "location": location,
        "properties": fields,
        **top,
    }


class FakeScanner:
    """The legacy scanner, with chosen results per detection."""

    def __init__(self, **results: list[dict[str, Any]]) -> None:
        self._results = results
        self.incomplete_scans: set[tuple[str, str]] = set()
        self.calls: list[tuple[str, str, Any]] = []
        self.failing: set[str] = set()

    def __getattr__(self, method: str) -> Any:
        if not method.startswith("scan_"):
            raise AttributeError(method)

        async def scan(region: str, rules: Any = None) -> list[OrphanResourceData]:
            self.calls.append((method, region, rules))
            if method in self.failing:
                self.incomplete_scans.add((method, region))
            return [
                OrphanResourceData(
                    resource_type="legacy",
                    resource_id=item["id"],
                    resource_name=item["name"],
                    region=region,
                    estimated_monthly_cost=9999.0,  # never to be used
                    resource_metadata={},
                )
                for item in self._results.get(method, [])
                if item["location"] == region
            ]

        return scan
