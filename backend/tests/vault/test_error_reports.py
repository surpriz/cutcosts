"""What Sentry receives when the code crashes with a token in hand."""

from collections.abc import Iterator
from typing import Any

import pytest
import sentry_sdk
from fastapi import FastAPI, Request
from httpx import AsyncClient
from sentry_sdk.transport import Transport

from app.core.config import settings
from app.core.error_tracking import error_tracking_options, init_error_tracking

TOKEN = "xoxb-very-secret-value-4f2a"


class Collector(Transport):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[str] = []

    def capture_envelope(self, envelope: Any) -> None:
        self.sent.extend(item.get_bytes().decode() for item in envelope.items)


@pytest.fixture
def collector() -> Iterator[Collector]:
    collector = Collector()
    options = {
        **error_tracking_options(),
        "dsn": "https://public@example.com/1",
        "traces_sample_rate": 0,
        "transport": collector,
    }
    sentry_sdk.init(**options)
    yield collector
    sentry_sdk.init()  # off again


async def test_an_error_report_carries_neither_variables_nor_body(collector: Collector) -> None:
    api = FastAPI()

    @api.post("/crash")
    async def crash(request: Request) -> None:
        received = (await request.json())["token"]
        raise RuntimeError(f"failed for a token of {len(received)} characters")

    async with AsyncClient(app=api, base_url="http://test") as client:
        with pytest.raises(RuntimeError):
            await client.post("/crash", json={"token": TOKEN})
    sentry_sdk.flush()

    assert any("failed for a token" in event for event in collector.sent)
    assert all(TOKEN not in event for event in collector.sent)


def test_no_dsn_no_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SENTRY_DSN", "")

    assert init_error_tracking() is False
