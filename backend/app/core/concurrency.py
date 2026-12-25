"""Run a scan over several regions at once without pushing the API limits."""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine, Iterable
from typing import Any, TypeVar

T = TypeVar("T")

GLOBAL_LANE = "global"  # IAM, S3, Route 53: services without a region


class RegionLanes:
    """One scan at a time in a given region, ``limit`` regions at once.

    AWS counts most API limits per account and per region. With a single lane
    per region, a parallel scan never calls a region harder than a sequential
    one did; only the number of regions visited together goes up.
    """

    def __init__(self, limit: int) -> None:
        self._slots = asyncio.Semaphore(limit)
        self._lanes: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def run(self, region: str, work: Callable[[], Awaitable[T]]) -> T:
        # Lane first: waiting for a busy region must not hold a slot.
        async with self._lanes[region], self._slots:
            return await work()


async def as_they_finish(jobs: Iterable[Coroutine[Any, Any, T]]) -> AsyncIterator[T]:
    """Yield results in order of completion. An error, or leaving, cancels the rest."""
    tasks = [asyncio.create_task(job) for job in jobs]
    try:
        for next_done in asyncio.as_completed(tasks):
            yield await next_done
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
