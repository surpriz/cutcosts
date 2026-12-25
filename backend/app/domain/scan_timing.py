"""Measure how long each step of a scan takes (V0-14).

Only measured values: a step that did not run has no entry, and a step that
failed is recorded with ``ok: false`` and the time it took to fail.
"""

import inspect
import time
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from functools import wraps
from typing import Any

Clock = Callable[[], float]


@dataclass(frozen=True)
class StepTiming:
    step: str
    region: str | None
    start: float  # seconds since the scan started
    seconds: float
    ok: bool

    def as_json(self) -> dict[str, Any]:
        return {
            "step": self.step,
            "region": self.region,
            "start": round(self.start, 3),
            "seconds": round(self.seconds, 3),
            "ok": self.ok,
        }


@dataclass
class ScanTimer:
    clock: Clock = time.monotonic
    timings: list[StepTiming] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._origin = self.clock()

    @property
    def elapsed(self) -> float:
        return self.clock() - self._origin

    @contextmanager
    def step(self, name: str, region: str | None = None) -> Iterator[None]:
        start = self.elapsed
        ok = False
        try:
            yield
            ok = True
        finally:
            self.timings.append(StepTiming(name, region, start, self.elapsed - start, ok))

    def as_json(self) -> list[dict[str, Any]]:
        return [timing.as_json() for timing in self.timings]

    def instrument(self, target: Any, prefix: str) -> None:
        """Time every ``scan_*`` coroutine method of ``target``, on this instance only.

        The region is the ``region`` argument when the method has one. Entry
        points that only call other scans keep their own, enclosing, entry.
        """
        for name in dir(target):
            if name.startswith("scan_"):
                method = getattr(target, name)
                if inspect.iscoroutinefunction(method):
                    setattr(target, name, self._timed(method, f"{prefix}.{name}"))

    def _timed(
        self, method: Callable[..., Awaitable[Any]], step: str
    ) -> Callable[..., Awaitable[Any]]:
        signature = inspect.signature(method)

        @wraps(method)
        async def timed(*args: Any, **kwargs: Any) -> Any:
            region = signature.bind_partial(*args, **kwargs).arguments.get("region")
            with self.step(step, region if isinstance(region, str) else None):
                return await method(*args, **kwargs)

        return timed
