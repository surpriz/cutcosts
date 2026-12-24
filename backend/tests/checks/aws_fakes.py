"""A fake aioboto3 session: canned answers per (service, region, operation).

Tests describe what AWS answers; anything not described fails the test, so a
control cannot silently call an API the test did not expect.
"""

import copy
import json
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from botocore.exceptions import ClientError

from app.checks.engine import CheckContext

Handler = Callable[..., Any] | dict[str, Any] | Exception


def client_error(code: str, operation: str = "Operation") -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": "fake"}}, operation)


class FakeAws:
    def __init__(self) -> None:
        self._handlers: dict[tuple[str, str, str], Handler] = {}
        self.calls: list[tuple[str, str | None, str, dict[str, Any]]] = []

    def on(self, service: str, operation: str, handler: Handler, region: str = "*") -> "FakeAws":
        self._handlers[(service, region, operation)] = handler
        return self

    def client(self, service: str, region_name: str | None = None, config: Any = None) -> "_Ctx":
        return _Ctx(_FakeClient(self, service, region_name))

    def resolve(self, service: str, region: str | None, operation: str) -> Handler:
        for key in ((service, region or "*", operation), (service, "*", operation)):
            if key in self._handlers:
                return self._handlers[key]
        raise AssertionError(f"Unexpected AWS call {service}.{operation} in {region}")

    def count(self, operation: str) -> int:
        return sum(1 for call in self.calls if call[2] == operation)


class _Ctx:
    def __init__(self, client: "_FakeClient") -> None:
        self._client = client

    async def __aenter__(self) -> "_FakeClient":
        return self._client

    async def __aexit__(self, *exc: object) -> None:
        return None


class _FakeClient:
    def __init__(self, aws: FakeAws, service: str, region: str | None) -> None:
        self._aws = aws
        self._service = service
        self._region = region

    def __getattr__(self, operation: str) -> Callable[..., Any]:
        async def call(**params: Any) -> Any:
            self._aws.calls.append((self._service, self._region, operation, params))
            handler = self._aws.resolve(self._service, self._region, operation)
            result = handler(**params) if callable(handler) else handler
            if isinstance(result, Exception):
                raise result
            return copy.deepcopy(result)

        return call


def price_list(
    *prices: tuple[str, dict[str, str]], begin_range: str | None = None
) -> dict[str, Any]:
    """``get_products`` answer with one product per (USD price, attributes)."""
    items = []
    for usd, attributes in prices:
        dimension: dict[str, Any] = {"pricePerUnit": {"USD": usd}}
        if begin_range is not None:
            dimension["beginRange"] = begin_range
        items.append(
            json.dumps(
                {
                    "product": {"attributes": attributes},
                    "terms": {"OnDemand": {"T1": {"priceDimensions": {"D1": dimension}}}},
                }
            )
        )
    return {"PriceList": items}


def no_prices() -> dict[str, Any]:
    return {"PriceList": []}


def context(aws: FakeAws, regions: tuple[str, ...] = ("eu-west-3",)) -> CheckContext:
    return CheckContext(
        organization_id=uuid.uuid4(),
        cloud_account_id=uuid.uuid4(),
        provider="aws",
        account_identifier="123456789012",
        account_name="acme-prod",
        billing_currency="USD",
        regions=regions,
        session=aws,
    )


def amount(value: str) -> Decimal:
    return Decimal(value)
