"""Parallel regions stay within bounds: one visit per region, a few regions at once."""

import asyncio
from collections import Counter

import pytest

from app.core.concurrency import RegionLanes, as_they_finish


async def test_one_visit_per_region_and_a_bounded_number_of_regions() -> None:
    lanes = RegionLanes(2)
    running: Counter[str] = Counter()
    most_regions = 0

    async def visit(region: str) -> None:
        nonlocal most_regions

        async def work() -> None:
            nonlocal most_regions
            running[region] += 1
            assert running[region] == 1
            most_regions = max(most_regions, sum(running.values()))
            await asyncio.sleep(0.001)
            running[region] -= 1

        await lanes.run(region, work)

    await asyncio.gather(*(visit(region) for region in ["a", "b", "c", "d"] * 3))
    assert most_regions == 2


async def test_waiting_for_a_busy_region_does_not_block_the_others() -> None:
    lanes = RegionLanes(2)
    release = asyncio.Event()

    async def done() -> str:
        return "b"

    first = asyncio.create_task(lanes.run("a", release.wait))
    second = asyncio.create_task(lanes.run("a", release.wait))
    await asyncio.sleep(0)
    assert await asyncio.wait_for(lanes.run("b", done), timeout=1) == "b"
    release.set()
    await asyncio.gather(first, second)


async def test_results_come_in_order_of_completion() -> None:
    async def job(name: str, delay: float) -> str:
        await asyncio.sleep(delay)
        return name

    jobs = [job("slow", 0.05), job("fast", 0)]
    assert [name async for name in as_they_finish(jobs)] == ["fast", "slow"]


async def test_an_error_cancels_the_other_jobs() -> None:
    cancelled = asyncio.Event()

    async def endless() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()

    async def broken() -> None:
        await asyncio.sleep(0)
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        async for _ in as_they_finish([endless(), broken()]):
            pass
    assert cancelled.is_set()
