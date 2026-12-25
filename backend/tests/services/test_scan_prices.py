"""One price lookup per scan, never two at once on a database session."""

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import pytest

from app.services import pricing_service
from app.services.pricing_service import ScanPrices


async def test_concurrent_regions_share_one_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    lookups: list[tuple[str, str]] = []
    open_sessions = 0

    @asynccontextmanager
    async def session() -> Any:
        nonlocal open_sessions
        open_sessions += 1
        assert open_sessions == 1
        yield object()
        open_sessions -= 1

    class FakePricing:
        def __init__(self, db: Any) -> None:
            pass

        async def get_aws_price(self, service: str, region: str) -> float:
            lookups.append((service, region))
            await asyncio.sleep(0)
            return 0.1

    monkeypatch.setattr(pricing_service, "PricingService", FakePricing)
    prices = ScanPrices(session)
    asked = [("elastic_ip", "eu-north-1"), ("elastic_ip", "us-east-1")] * 3
    assert await asyncio.gather(*(prices.get_aws_price(*key) for key in asked)) == [0.1] * 6
    assert sorted(lookups) == sorted(set(asked))
