"""Step timings of a scan (V0-14)."""

import pytest

from app.domain.scan_timing import ScanTimer


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Provider:
    def __init__(self, clock: Clock) -> None:
        self.clock = clock

    async def scan_volumes(self, region: str, rules: dict | None = None) -> list[str]:
        self.clock.now += 3
        return [region]

    async def scan_buckets(self, rules: dict | None = None) -> list[str]:
        self.clock.now += 1
        raise RuntimeError("denied")

    async def scan_all(self, region: str) -> list[str]:
        return await self.scan_volumes(region)

    def scan_label(self) -> str:
        return "not a coroutine"


async def test_instrumented_methods_are_timed_with_their_region() -> None:
    clock = Clock()
    timer = ScanTimer(clock)
    provider = Provider(clock)
    timer.instrument(provider, "waste")

    clock.now += 2
    assert await provider.scan_all("eu-west-3") == ["eu-west-3"]
    with pytest.raises(RuntimeError):
        await provider.scan_buckets()

    assert timer.as_json() == [
        {"step": "waste.scan_volumes", "region": "eu-west-3", "start": 2, "seconds": 3, "ok": True},
        {"step": "waste.scan_all", "region": "eu-west-3", "start": 2, "seconds": 3, "ok": True},
        {"step": "waste.scan_buckets", "region": None, "start": 5, "seconds": 1, "ok": False},
    ]
    assert provider.scan_label() == "not a coroutine"
