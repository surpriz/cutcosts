"""What Azure Monitor measured on a resource over the last 30 days.

"No use" is claimed only when Azure watched the resource nearly all that time.
A metric that is absent proves nothing by itself: each control names one that
is always there while the resource runs, and reads the others next to it.
"""

from datetime import UTC, datetime, timedelta

from app.checks.azure.client import AzureCaller
from app.checks.azure.vm_sizing import _points

METRICS_VERSION = "2023-10-01"
DAYS = 30
WATCHED_HOURS = 24 * 28  # two days of margin for gaps in the measurements


class Usage:
    """Hourly points, by metric and aggregation."""

    def __init__(self, points: dict[tuple[str, str], list[float]]) -> None:
        self._points = points

    def watched(self, metric: str, aggregation: str) -> bool:
        return len(self._points.get((metric, aggregation), [])) >= WATCHED_HOURS

    def total(self, metric: str) -> float:
        return sum(self._points.get((metric, "total"), []))

    def peak(self, metric: str) -> float:
        return max(self._points.get((metric, "maximum"), []), default=0.0)

    def average(self, metric: str) -> float:
        """Highest hourly average: one busy hour is enough to be in use."""
        return max(self._points.get((metric, "average"), []), default=0.0)


async def measured(
    azure: AzureCaller, resource_id: str, metrics: dict[str, str], where: str = ""
) -> Usage:
    """``metrics``: name -> aggregation ("total", "maximum" or "average").

    One call per aggregation: Azure refuses a metric asked with one it lacks.
    """
    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=DAYS)
    points: dict[tuple[str, str], list[float]] = {}
    for aggregation in sorted(set(metrics.values())):
        names = [name for name, wanted in metrics.items() if wanted == aggregation]
        answer = await azure.get(
            f"{resource_id}/providers/Microsoft.Insights/metrics",
            METRICS_VERSION,
            metricnames=",".join(names),
            timespan=f"{start:%Y-%m-%dT%H:%M:%SZ}/{end:%Y-%m-%dT%H:%M:%SZ}",
            interval="PT1H",
            aggregation=aggregation.capitalize(),
            **({"$filter": where} if where else {}),
        )
        for name in names:
            points[name, aggregation] = _points(answer or {}, name, aggregation)
    return Usage(points)
