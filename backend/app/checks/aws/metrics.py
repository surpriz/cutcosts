"""CloudWatch readings over the window the savings are measured on."""

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from app.checks.aws.client import AwsCaller
from app.checks.aws.paid_usage import WINDOW_DAYS, WINDOW_HOURS

# A few missing hours are normal. Less than this is not two weeks of usage.
MIN_HOURS = int(WINDOW_HOURS * 0.95)


def window_start(now: datetime | None = None) -> datetime:
    return (now or datetime.now(timezone.utc)) - timedelta(days=WINDOW_DAYS)


async def hourly(
    aws: AwsCaller,
    cloudwatch: Any,
    namespace: str,
    metric: str,
    dimensions: dict[str, str],
    statistics: Sequence[str],
) -> list[dict[str, Any]]:
    """One point per hour the resource reported something, at most two weeks."""
    now = datetime.now(timezone.utc)
    response = await aws.require(
        cloudwatch,
        "get_metric_statistics",
        Namespace=namespace,
        MetricName=metric,
        Dimensions=[{"Name": name, "Value": value} for name, value in dimensions.items()],
        StartTime=window_start(now),
        EndTime=now,
        Period=3600,
        Statistics=list(statistics),
    )
    points: list[dict[str, Any]] = response.get("Datapoints", [])
    return points
