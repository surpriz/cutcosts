"""Plumbing of the Azure controls: retries, pages, bill, permissions, scan."""

import json
import re
import sys
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.checks.azure  # noqa: F401 - registers the controls
from app.checks.azure import AZURE_CHECKS
from app.checks.azure.client import MAX_RETRIES, AzureCaller
from app.checks.azure.disk_exports import DiskExportLink
from app.checks.azure.pricing import CostBook, disk_tier
from app.checks.azure.scan import run_azure_controls
from app.checks.engine import CheckRegistry, registry
from app.checks.engine.base import CheckFailedError
from app.domain.enums import FindingStatus
from app.models.finding import Control, Finding
from app.models.scan import Scan
from tests.checks.azure_fakes import SCOPE, FakeAzure, bill, error, resource
from tests.factories import FX, make_tenant

DISKS, SNAPSHOTS = "Microsoft.Compute/disks", "Microsoft.Compute/snapshots"
ROLE = Path(__file__).resolve().parents[2] / "app/assets/azure/cutcosts-readonly-role.json"


def _caller(azure: FakeAzure) -> AzureCaller:
    return AzureCaller("AZ-XX", azure.session())


class TestCaller:
    async def test_429_waits_what_azure_asks_then_succeeds(self) -> None:
        answers: list[Any] = [
            error(429, "TooManyRequests", **{"Retry-After": "17"}),
            error(
                429,
                "TooManyRequests",
                **{"x-ms-ratelimit-microsoft.costmanagement-entity-retry-after": "40"},
            ),
            [{"id": "a"}],
        ]
        azure = FakeAzure().provide(DISKS, lambda _: answers.pop(0))
        items = await _caller(azure).require_list(f"{SCOPE}/providers/{DISKS}", "2024-03-02")
        assert items == [{"id": "a"}]
        assert 17 <= azure.waits[0] <= 18 and 40 <= azure.waits[1] <= 41

    async def test_endless_throttling_fails_and_is_never_an_empty_answer(self) -> None:
        azure = FakeAzure().provide(DISKS, lambda _: error(429, "TooManyRequests"))
        with pytest.raises(CheckFailedError) as raised:
            await _caller(azure).require_list(f"{SCOPE}/providers/{DISKS}", "2024-03-02")
        assert raised.value.code == "TooManyRequests"
        assert len(azure.waits) == MAX_RETRIES

    async def test_a_very_long_wait_is_not_waited(self) -> None:
        azure = FakeAzure().provide(DISKS, error(429, "Busy", **{"Retry-After": "3600"}))
        with pytest.raises(CheckFailedError):
            await _caller(azure).require_list(f"{SCOPE}/providers/{DISKS}", "2024-03-02")
        assert azure.waits == []

    async def test_pages_are_followed_and_a_throttled_page_is_retried(self) -> None:
        second = f"https://management.azure.com{SCOPE}/page2?api-version=1&$skiptoken=x"
        later: list[Any] = [error(429, "TooManyRequests"), [{"id": "b"}]]
        azure = FakeAzure().provide(DISKS, {"value": [{"id": "a"}], "nextLink": second})
        azure.on(f"{SCOPE}/page2", lambda _: later.pop(0))
        items = await _caller(azure).require_list(f"{SCOPE}/providers/{DISKS}", "2024-03-02")
        assert [i["id"] for i in items] == ["a", "b"]

    async def test_the_token_never_leaves_azure(self) -> None:
        azure = FakeAzure().provide(DISKS, {"value": [], "nextLink": "https://evil.example/x"})
        with pytest.raises(CheckFailedError, match="UnexpectedLink"):
            await _caller(azure).require_list(f"{SCOPE}/providers/{DISKS}", "2024-03-02")

    async def test_the_message_of_azure_is_never_kept(self) -> None:
        azure = FakeAzure().provide(DISKS, error(403, "AuthorizationFailed"))
        with pytest.raises(CheckFailedError) as raised:
            await _caller(azure).require_list(f"{SCOPE}/providers/{DISKS}", "2024-03-02")
        assert "SENSITIVE" not in str(raised.value)

    async def test_network_errors_are_retried(self) -> None:
        def broken(_request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down")

        azure = FakeAzure().provide(DISKS, broken)
        with pytest.raises(CheckFailedError, match="ConnectError"):
            await _caller(azure).require_list(f"{SCOPE}/providers/{DISKS}", "2024-03-02")
        assert len(azure.waits) == MAX_RETRIES


class TestCosts:
    async def test_the_bill_is_read_once_and_ids_ignore_case(self) -> None:
        azure = FakeAzure().provide(
            "Microsoft.CostManagement/query", bill({"/Subscriptions/X/vm": 12.345})
        )
        book, caller = CostBook("EUR"), _caller(azure)
        assert str((await book.billed(caller, "/subscriptions/x/VM")).money.amount) in (
            "12.35",
            "12.34",
        )
        assert not (await book.billed(caller, "/other")).known
        assert azure.count("CostManagement/query") == 1
        body = json.loads(azure.requests[0].content)
        assert body["type"] == "ActualCost" and body["timeframe"] == "Custom"

    async def test_several_prices_are_ambiguous_not_averaged(self) -> None:
        items = [{"retailPrice": p, "tierMinimumUnits": 0} for p in (1, 2)]
        azure = FakeAzure().on("prices", {"Items": items})
        book = CostBook("EUR", transport=httpx.MockTransport(azure.handle))
        cost = await book.public_ip_month("westeurope", "Standard", "Static")
        assert (cost.known, cost.basis["reason"]) == (False, "several prices match")

    def test_disk_tiers(self) -> None:
        assert disk_tier("Premium", 128) == "P10"
        assert disk_tier("StandardSSD", 129) == "E15"
        assert disk_tier("Standard", 10) == "S4"
        assert disk_tier("UltraSSD", 10) is None


class TestRegistration:
    def test_twenty_controls_with_bilingual_titles_and_a_justified_severity(self) -> None:
        ids = {check.spec.id for check in registry.for_provider("azure")}
        assert ids == {f"AZ-{n:02d}" for n in range(1, 21)}
        for check_class in AZURE_CHECKS:
            spec = check_class.spec
            assert spec.title_en and spec.title_fr and spec.title_en != spec.title_fr
            assert "severity" in (sys.modules[check_class.__module__].__doc__ or "")

    def test_every_control_only_reads(self) -> None:
        for check_class in AZURE_CHECKS:
            assert check_class.required_actions, check_class.spec.id
            assert all(a.endswith("/read") for a in check_class.required_actions)

    def test_the_role_allows_everything_the_controls_read(self) -> None:
        document = json.loads(ROLE.read_text(encoding="utf-8"))
        [permission] = document["resources"][0]["properties"]["permissions"]
        assert permission["actions"] == ["*/read"]
        for check_class in AZURE_CHECKS:
            for action in check_class.required_actions:
                refused = [
                    pattern
                    for pattern in permission["notActions"]
                    if re.fullmatch(re.escape(pattern).replace(r"\*", ".+"), action, re.I)
                ]
                assert refused == [], f"{check_class.spec.id}: {action}"


class TestScan:
    async def test_findings_are_stored_then_resolved_and_a_failure_resolves_nothing(
        self, db_session: AsyncSession
    ) -> None:
        tenant = await make_tenant(db_session, "a@example.com")
        only_exports = CheckRegistry()
        only_exports.register(DiskExportLink())

        async def scan(disks: Any) -> tuple[Scan, list[str]]:
            azure = FakeAzure().provide(DISKS, disks).provide(SNAPSHOTS, [])
            row = Scan(cloud_account_id=tenant.account.id)
            db_session.add(row)
            await db_session.flush()
            result = await run_azure_controls(
                db_session, tenant.account, row, azure.session(), FX, checks=only_exports
            )
            row.error_message = result.error_summary()
            stored = (await db_session.execute(select(Finding))).scalars().all()
            for finding in stored:
                assert finding.organization_id == tenant.organization.id
            return row, [f.status for f in stored]

        exported = [resource(DISKS, "d1", diskState="ActiveSAS")]
        assert (await scan(exported))[1] == [FindingStatus.OPEN.value]
        control = await db_session.get(Control, "AZ-02")
        assert control is not None and control.provider == "azure"

        row, statuses = await scan(error(403, "AuthorizationFailed"))
        assert statuses == [FindingStatus.OPEN.value]
        assert row.error_message == "Controls that could not run: AZ-02 (AuthorizationFailed)"

        assert (await scan([]))[1] == [FindingStatus.RESOLVED.value]
