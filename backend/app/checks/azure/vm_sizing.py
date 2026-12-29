"""A smaller size for a virtual machine, only when measurements prove it fits.

The legacy scanner halves the number in the size name, which can give a size
that does not exist (D4s_v4 -> D2s_v2). Here the size comes from the list of
sizes Azure really offers in the region.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.checks.azure.client import AzureCaller
from app.checks.azure.common import properties

DAYS = 30
MIN_HOURS = 24 * 14  # two full weeks of measurements
# Half the processors: a peak of 40 % becomes 80 % on the new size.
MAX_PEAK_CPU = 40.0
# Memory that is too small kills a program: more margin than for the CPU.
MAX_PEAK_MEMORY_SHARE = 0.75
_NAME = re.compile(r"^(?P<prefix>[A-Za-z]+_[A-Z]+)(?P<number>\d+)(?P<rest>[a-z]*(_v\d+)?)$")


@dataclass(frozen=True)
class VmSize:
    name: str
    vcpus: int
    memory_gb: float
    max_disks: int
    max_network_cards: int


@dataclass(frozen=True)
class Usage:
    hours: int
    average_cpu: float
    peak_cpu: float  # 95th percentile of the hourly maximum
    lowest_free_memory_gb: float | None


def _size(item: dict[str, Any]) -> VmSize | None:
    values = {str(c.get("name")): str(c.get("value")) for c in item.get("capabilities") or []}
    try:
        return VmSize(
            name=str(item["name"]),
            vcpus=int(values["vCPUs"]),
            memory_gb=float(values["MemoryGB"]),
            max_disks=int(values.get("MaxDataDiskCount", "0")),
            max_network_cards=int(values.get("MaxNetworkInterfaces", "0")),
        )
    except (KeyError, ValueError):
        return None


async def sizes_in(azure: AzureCaller, region: str) -> dict[str, VmSize]:
    """Sizes this subscription may create in the region."""
    items = await azure.require_list(
        f"{azure.session.scope}/providers/Microsoft.Compute/skus",
        "2021-07-01",
        **{"$filter": f"location eq '{region}'"},
    )
    found: dict[str, VmSize] = {}
    for item in items:
        blocked = any(r.get("type") == "Location" for r in item.get("restrictions") or [])
        size = _size(item) if item.get("resourceType") == "virtualMachines" else None
        # A size sold out for new machines may still be the one in use.
        if size and not blocked:
            found[size.name.lower()] = size
        elif size:
            found.setdefault(f"blocked:{size.name.lower()}", size)
    return found


def smaller_size(current: str, sizes: dict[str, VmSize], vm: dict[str, Any]) -> VmSize | None:
    """Same series and generation, half the processors, enough disks and cards."""
    now = sizes.get(current.lower()) or sizes.get(f"blocked:{current.lower()}")
    name = _NAME.match(current)
    if now is None or name is None or now.vcpus < 2 or now.vcpus % 2:
        return None
    disks = len((properties(vm).get("storageProfile") or {}).get("dataDisks") or [])
    cards = len((properties(vm).get("networkProfile") or {}).get("networkInterfaces") or [])
    for key, size in sizes.items():
        other = _NAME.match(size.name)
        if (
            not key.startswith("blocked:")
            and other
            and other["prefix"].lower() == name["prefix"].lower()
            and other["rest"].lower() == name["rest"].lower()
            and size.vcpus * 2 == now.vcpus
            and size.max_disks >= disks
            and size.max_network_cards >= cards
        ):
            return size
    return None


def current_size(current: str, sizes: dict[str, VmSize]) -> VmSize | None:
    return sizes.get(current.lower()) or sizes.get(f"blocked:{current.lower()}")


def _points(answer: dict[str, Any], metric: str, field: str) -> list[float]:
    return [
        float(point[field])
        for item in answer.get("value") or []
        if (item.get("name") or {}).get("value") == metric
        for series in item.get("timeseries") or []
        for point in series.get("data") or []
        if point.get(field) is not None
    ]


def percentile(values: Sequence[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(int(len(ordered) * share), len(ordered) - 1)]


async def measured_usage(azure: AzureCaller, vm_id: str) -> Usage | None:
    """Real use over the last 30 days, or None when there is too little of it."""
    end = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = end - timedelta(days=DAYS)
    answer = await azure.get(
        f"{vm_id}/providers/Microsoft.Insights/metrics",
        "2023-10-01",
        metricnames="Percentage CPU,Available Memory Bytes",
        timespan=f"{start:%Y-%m-%dT%H:%M:%SZ}/{end:%Y-%m-%dT%H:%M:%SZ}",
        interval="PT1H",
        aggregation="Average,Maximum,Minimum",
    )
    averages = _points(answer or {}, "Percentage CPU", "average")
    peaks = _points(answer or {}, "Percentage CPU", "maximum")
    free = _points(answer or {}, "Available Memory Bytes", "minimum")
    if len(averages) < MIN_HOURS or len(peaks) < MIN_HOURS:
        return None
    return Usage(
        hours=len(averages),
        average_cpu=round(sum(averages) / len(averages), 1),
        peak_cpu=round(percentile(peaks, 0.95), 1),
        lowest_free_memory_gb=round(min(free) / 1024**3, 2) if len(free) >= MIN_HOURS else None,
    )


def fits(usage: Usage, now: VmSize, new: VmSize) -> bool:
    if usage.peak_cpu > MAX_PEAK_CPU:
        return False
    if usage.lowest_free_memory_gb is None:
        # Not measured: accepted only when memory is halved, never more. The
        # fix tells to check it first.
        return new.memory_gb * 2 >= now.memory_gb
    peak = now.memory_gb - usage.lowest_free_memory_gb
    return peak <= new.memory_gb * MAX_PEAK_MEMORY_SHARE
