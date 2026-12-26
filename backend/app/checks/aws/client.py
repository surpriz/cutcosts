"""AWS calls made by the native controls: read-only, rate-limit aware.

Two layers of retry against API rate limits:
1. botocore's adaptive mode (client-side rate limiting + backoff, 10 attempts);
2. if a throttling error still comes out, a few more attempts here with an
   exponential backoff, before the control gives up and fails.

Any other AWS error makes the control fail (``CheckFailedError``). The only
errors turned into an answer are the ones a control declares as such, e.g.
``NoSuchBucketPolicy`` meaning "this bucket has no policy".
"""

import asyncio
import random
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from typing import Any

from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.checks.engine.base import CheckFailedError

AWS_CONFIG = Config(
    connect_timeout=20,
    read_timeout=60,
    retries={"max_attempts": 10, "mode": "adaptive"},
)

THROTTLING_CODES = frozenset(
    {
        "Throttling",
        "ThrottlingException",
        "ThrottledException",
        "RequestThrottled",
        "RequestThrottledException",
        "TooManyRequestsException",
        "RequestLimitExceeded",
        "SlowDown",
        "PriorRequestNotComplete",  # Route 53
        "BandwidthLimitExceeded",
    }
)
EXTRA_THROTTLE_ATTEMPTS = 4
BACKOFF_BASE_SECONDS = 2.0
GLOBAL_REGION = "us-east-1"

Sleeper = Callable[[float], Awaitable[None]]

# operation -> ((request parameter, response field), ...)
PAGINATION_TOKENS: dict[str, tuple[tuple[str, str], ...]] = {
    "describe_snapshots": (("NextToken", "NextToken"),),
    "describe_security_groups": (("NextToken", "NextToken"),),
    "describe_network_interfaces": (("NextToken", "NextToken"),),
    "describe_db_instances": (("Marker", "Marker"),),
    "describe_db_snapshots": (("Marker", "Marker"),),
    "describe_db_cluster_snapshots": (("Marker", "Marker"),),
    "describe_environments": (("NextToken", "NextToken"),),
    "describe_volumes": (("NextToken", "NextToken"),),
    "list_detectors": (("NextToken", "NextToken"),),
    "list_users": (("Marker", "Marker"),),
    "list_access_keys": (("Marker", "Marker"),),
    "list_functions": (("Marker", "NextMarker"),),
    "list_clusters": (("nextToken", "nextToken"),),  # ECS and EKS
    "list_services": (("nextToken", "nextToken"),),
    "list_nodegroups": (("nextToken", "nextToken"),),
    "describe_scalable_targets": (("NextToken", "NextToken"),),
    "describe_instances": (("NextToken", "NextToken"),),
    "describe_spot_price_history": (("NextToken", "NextToken"),),
    "list_hosted_zones": (("Marker", "NextMarker"),),
    "list_resource_record_sets": (
        ("StartRecordName", "NextRecordName"),
        ("StartRecordType", "NextRecordType"),
        ("StartRecordIdentifier", "NextRecordIdentifier"),
    ),
}


def error_code(exc: ClientError) -> str:
    return str(exc.response.get("Error", {}).get("Code", "Unknown"))


class AwsCaller:
    """Calls AWS operations for one control, with retry on throttling."""

    def __init__(self, control_id: str, sleep: Sleeper = asyncio.sleep) -> None:
        self.control_id = control_id
        self._sleep = sleep

    async def call(
        self,
        client: Any,
        operation: str,
        *,
        absent: Collection[str] = (),
        **params: Any,
    ) -> dict[str, Any] | None:
        """Return the response, or None when AWS answers with a code in ``absent``."""
        for attempt in range(EXTRA_THROTTLE_ATTEMPTS + 1):
            try:
                response: dict[str, Any] = await getattr(client, operation)(**params)
                return response
            except ClientError as exc:
                code = error_code(exc)
                if code in absent:
                    return None
                if code in THROTTLING_CODES and attempt < EXTRA_THROTTLE_ATTEMPTS:
                    await self._sleep(BACKOFF_BASE_SECONDS * (2**attempt) + random.uniform(0, 1))
                    continue
                raise CheckFailedError(self.control_id, code, operation) from exc
            except BotoCoreError as exc:
                raise CheckFailedError(self.control_id, type(exc).__name__, operation) from exc
        raise CheckFailedError(self.control_id, "Throttling", operation)  # pragma: no cover

    async def require(self, client: Any, operation: str, **params: Any) -> dict[str, Any]:
        response = await self.call(client, operation, **params)
        if response is None:  # pragma: no cover - only possible with ``absent``
            raise CheckFailedError(self.control_id, "EmptyResponse", operation)
        return response

    async def paginate(
        self,
        client: Any,
        operation: str,
        result_key: str,
        **params: Any,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield every item of a paginated operation.

        Pages go through ``call`` one by one, so throttling on page 7 is
        retried instead of losing the first six.
        """
        try:
            tokens = PAGINATION_TOKENS[operation]
        except KeyError as exc:  # a programming error, not an AWS one
            raise CheckFailedError(self.control_id, "UnknownPagination", operation) from exc

        request = dict(params)
        while True:
            page = await self.require(client, operation, **request)
            for item in page.get(result_key, []):
                yield item
            if page.get("IsTruncated") is False:
                return
            next_values = {name: page.get(field) for name, field in tokens}
            if not any(next_values.values()):
                return
            for name, value in next_values.items():
                if value is None:
                    request.pop(name, None)
                else:
                    request[name] = value

    async def collect(
        self, client: Any, operation: str, result_key: str, **params: Any
    ) -> list[dict[str, Any]]:
        return [item async for item in self.paginate(client, operation, result_key, **params)]


def require_regions(control_id: str, regions: Collection[str]) -> tuple[str, ...]:
    if not regions:
        raise CheckFailedError(control_id, "NoRegions", "no region to inspect")
    return tuple(regions)
