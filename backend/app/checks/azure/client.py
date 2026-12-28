"""Azure calls made by the native controls: read-only, rate-limit aware.

Everything goes through Azure Resource Manager. The only POST is the Cost
Management query: it reads the bill, it changes nothing.

Azure answers 429 with the number of seconds to wait. That delay is respected
(a request sent earlier is refused and restarts the wait), then the call is
retried a few times before the control gives up and fails. Any other error
makes the control fail (``CheckFailedError``), except the codes a control
declares as an answer, e.g. "this account has no blob service".
"""

import asyncio
import random
import re
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
from azure.core.exceptions import AzureError

from app.checks.engine.base import CheckFailedError

ARM_URL = "https://management.azure.com"
ARM_SCOPE = f"{ARM_URL}/.default"
RETRIED_STATUS = frozenset({429, 502, 503, 504})
MAX_RETRIES = 5
BACKOFF_BASE_SECONDS = 2.0
# Beyond this, waiting would keep a scan worker busy for nothing.
MAX_WAIT_SECONDS = 120.0
MAX_PAGES = 500
TIMEOUT = httpx.Timeout(60.0, connect=20.0)

Sleeper = Callable[[float], Awaitable[None]]


@dataclass
class AzureSession:
    """Read access to one subscription, in ``CheckContext.session``.

    ``scanner`` is the legacy scanner (``AzureProvider``), whose detections the
    waste controls reuse. ``resource_groups`` limits the scan when the customer
    asked for it.
    """

    credential: Any
    subscription_id: str
    resource_groups: tuple[str, ...] = ()
    scanner: Any = None
    transport: httpx.AsyncBaseTransport | None = None
    sleep: Sleeper = field(default=asyncio.sleep)

    @property
    def scope(self) -> str:
        return f"/subscriptions/{self.subscription_id}"

    def in_scope(self, resource_id: str) -> bool:
        if not self.resource_groups:
            return True
        match = re.search(r"/resourcegroups/([^/]+)", resource_id, re.IGNORECASE)
        wanted = {group.lower() for group in self.resource_groups}
        return bool(match and match.group(1).lower() in wanted)


def _error_code(response: httpx.Response) -> str:
    """Azure's own error code. Never the message: it can quote customer data."""
    try:
        body = response.json()
        error = body.get("error", body)
        code = re.sub(r"[^A-Za-z0-9]", "", str(error.get("code") or ""))[:64]
    except (ValueError, AttributeError):
        code = ""
    return code or f"Http{response.status_code}"


def retry_delay(response: httpx.Response, attempt: int) -> float:
    """Longest wait Azure asks for, or an exponential backoff when it says nothing.

    Cost Management uses its own headers, one per kind of quota
    (``x-ms-ratelimit-microsoft.costmanagement-*-retry-after``).
    """
    asked = []
    for name, value in response.headers.items():
        if name.lower().endswith("retry-after"):
            try:
                asked.append(float(value))
            except ValueError:
                continue
    if asked:
        return max(asked) + random.uniform(0, 1)
    return float(BACKOFF_BASE_SECONDS * 2**attempt) + random.uniform(0, 1)


class AzureCaller:
    """Calls Azure Resource Manager for one control."""

    def __init__(self, control_id: str, session: AzureSession) -> None:
        self.control_id = control_id
        self.session = session

    async def _token(self) -> str:
        try:
            # The Azure credential keeps the token and renews it when needed.
            token = await asyncio.to_thread(self.session.credential.get_token, ARM_SCOPE)
        except AzureError as exc:
            raise CheckFailedError(self.control_id, "SignInRefused") from exc
        return str(token.token)

    async def _send(
        self,
        method: str,
        url: str,
        absent: Collection[str],
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        parts = urlsplit(url)
        # The token must never follow a link outside Azure.
        if (parts.scheme, parts.netloc) != ("https", urlsplit(ARM_URL).netloc):
            raise CheckFailedError(self.control_id, "UnexpectedLink")
        async with httpx.AsyncClient(
            timeout=TIMEOUT, transport=self.session.transport, follow_redirects=False
        ) as client:
            for attempt in range(MAX_RETRIES + 1):
                token = await self._token()
                try:
                    response = await client.request(
                        method, url, json=body, headers={"Authorization": f"Bearer {token}"}
                    )
                except httpx.HTTPError as exc:
                    if attempt < MAX_RETRIES and isinstance(exc, httpx.TransportError):
                        await self.session.sleep(BACKOFF_BASE_SECONDS * 2**attempt)
                        continue
                    raise CheckFailedError(self.control_id, type(exc).__name__) from exc
                if response.status_code in RETRIED_STATUS and attempt < MAX_RETRIES:
                    delay = retry_delay(response, attempt)
                    if delay <= MAX_WAIT_SECONDS:
                        await self.session.sleep(delay)
                        continue
                break
        if response.status_code == 204:
            return {}
        if response.status_code != 200:
            code = _error_code(response)
            if code in absent:
                return None
            raise CheckFailedError(self.control_id, code, parts.path.rsplit("/", 1)[-1])
        try:
            answer = response.json()
        except ValueError as exc:
            raise CheckFailedError(self.control_id, "UnreadableAnswer") from exc
        if not isinstance(answer, dict):
            raise CheckFailedError(self.control_id, "UnreadableAnswer")
        return answer

    @staticmethod
    def _url(path: str, api_version: str, params: dict[str, str]) -> str:
        return f"{ARM_URL}{path}?{urlencode({'api-version': api_version, **params})}"

    async def get(
        self, path: str, api_version: str, *, absent: Collection[str] = (), **params: str
    ) -> dict[str, Any] | None:
        """Return the answer, or None when Azure replies with a code in ``absent``."""
        return await self._send("GET", self._url(path, api_version, params), absent)

    async def list_all(
        self, path: str, api_version: str, *, absent: Collection[str] = (), **params: str
    ) -> list[dict[str, Any]] | None:
        """Every item of a listing, page after page. None for a code in ``absent``.

        A listing that cannot be read to the end fails: the first pages alone
        must never pass for the whole.
        """
        url: str | None = self._url(path, api_version, params)
        items: list[dict[str, Any]] = []
        for _ in range(MAX_PAGES):
            if not url:
                return items
            page = await self._send("GET", url, absent)
            if page is None:
                return None
            items.extend(page.get("value") or [])
            url = page.get("nextLink")
        raise CheckFailedError(self.control_id, "TooManyPages")

    async def require_list(
        self, path: str, api_version: str, **params: str
    ) -> list[dict[str, Any]]:
        return await self.list_all(path, api_version, **params) or []

    async def query(self, path: str, api_version: str, body: dict[str, Any]) -> dict[str, Any]:
        """Cost Management query, pages merged in ``properties.rows``."""
        url: str | None = self._url(path, api_version, {})
        merged: dict[str, Any] = {}
        for _ in range(MAX_PAGES):
            if not url:
                return merged
            answer = await self._send("POST", url, (), body) or {}
            properties = answer.get("properties") or {}
            if merged:
                merged["rows"].extend(properties.get("rows") or [])
            else:
                merged = {
                    "columns": properties.get("columns") or [],
                    "rows": list(properties.get("rows") or []),
                }
            url = properties.get("nextLink")
        raise CheckFailedError(self.control_id, "TooManyPages")
