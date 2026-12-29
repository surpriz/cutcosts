"""How a scan reaches an Azure subscription, and what it never calls."""

import re
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from azure.core.exceptions import ClientAuthenticationError
from azure.identity import ClientSecretCredential
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.checks.engine.runner import ControlRun, ControlRunStatus, EngineRunResult
from app.core.config import settings
from app.core.security import credential_encryption
from app.models.organization import AuditLog
from app.models.scan import Scan
from app.providers import azure_session
from app.providers.azure import AzureProvider
from app.providers.azure_session import (
    AzureAccessRefusedError,
    AzureConnectionError,
    AzureTarget,
    azure_provider_args,
    verify_access,
)
from app.workers import tasks
from tests.azure_fakes import PRINCIPAL, SUBSCRIPTION, TENANT, FakeAzure, FakeCredential
from tests.factories import FX, make_tenant

CODE = "c" * 43
TARGET = AzureTarget(SUBSCRIPTION, TENANT, PRINCIPAL, CODE)
APP = Path(__file__).resolve().parents[2] / "app"
LEGACY = '{"tenant_id": "t", "client_id": "c", "client_secret": "s", "subscription_id": "sub"}'


@pytest.fixture
def azure(monkeypatch: pytest.MonkeyPatch) -> FakeAzure:
    fake = FakeAzure()
    real_client = httpx.AsyncClient
    monkeypatch.setattr(azure_session, "app_credential", FakeCredential)
    monkeypatch.setattr(settings, "CUTCOSTS_AZURE_CLIENT_ID", "cutcosts-app-id")
    monkeypatch.setattr(
        azure_session.httpx,
        "AsyncClient",
        lambda **_: real_client(transport=httpx.MockTransport(fake.handler)),
    )
    return fake


class TestVerifyAccess:
    async def test_accepts_the_deployed_role(self, azure: FakeAzure) -> None:
        azure.deploy(CODE)
        assert (await verify_access(TARGET))["subscription_name"] == "Prod"

    @pytest.mark.parametrize(
        "change",
        [
            {"description": "CutCosts connection " + "x" * 43},
            {"description": None},
            {"principalId": SUBSCRIPTION},
            {"scope": f"/subscriptions/{SUBSCRIPTION}/resourceGroups/one"},
            {"scope": "/providers/Microsoft.Management/managementGroups/root"},
            {"roleDefinitionId": f"/subscriptions/{SUBSCRIPTION}/providers/x/Reader"},
        ],
        ids=["other-code", "no-code", "principal", "narrower", "wider", "built-in-role"],
    )
    async def test_refuses_any_other_assignment(
        self, azure: FakeAzure, change: dict[str, Any]
    ) -> None:
        azure.deploy(CODE, **change)
        with pytest.raises(AzureAccessRefusedError):
            await verify_access(TARGET)

    async def test_refuses_a_subscription_of_another_tenant(self, azure: FakeAzure) -> None:
        azure.tenant_id = PRINCIPAL
        azure.deploy(CODE)
        with pytest.raises(AzureAccessRefusedError):
            await verify_access(TARGET)

    async def test_an_azure_outage_is_not_a_refusal(self, azure: FakeAzure) -> None:
        azure.subscription_status = 503
        with pytest.raises(AzureConnectionError) as caught:
            await verify_access(TARGET)
        assert not isinstance(caught.value, AzureAccessRefusedError)

    async def test_never_sends_the_token_outside_azure(self, azure: FakeAzure) -> None:
        azure.next_link = "https://evil.example/steal"
        with pytest.raises(AzureConnectionError):
            await verify_access(TARGET)
        assert all("evil.example" not in call for call in azure.calls)

    async def test_a_sign_in_error_keeps_only_its_code(self, azure: FakeAzure) -> None:
        credential = MagicMock()
        credential.get_token.side_effect = ClientAuthenticationError("AADSTS700016: private text")
        with pytest.raises(AzureConnectionError, match="AADSTS700016") as caught:
            await verify_access(TARGET, credential)
        assert "private text" not in str(caught.value)


async def test_legacy_account_still_scans_with_its_own_secret() -> None:
    account = SimpleNamespace(
        connection_method="legacy_keys",
        credentials_encrypted=credential_encryption.encrypt(LEGACY),
    )
    provider = AzureProvider(**await azure_provider_args(account))

    credential = provider.azure_credential()
    assert isinstance(credential, ClientSecretCredential)
    assert (provider.tenant_id, provider.client_id, provider.client_secret) == ("t", "c", "s")
    assert provider.is_blocked("storage_accounts") is False
    assert provider.blocked_checks == set()


def test_scanners_get_their_credential_from_one_place() -> None:
    for path in ("providers/azure.py", "services/inventory_scanner.py"):
        source = (APP / path).read_text(encoding="utf-8")
        built = re.findall(r"\w*Credential\(", source)
        expected = ["ClientSecretCredential("] if path.endswith("azure.py") else []
        assert [name for name in built if name == "ClientSecretCredential("] == expected


async def test_calls_that_return_keys_or_data_are_never_made(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every Azure client explodes: a blocked check must not even build one."""
    boom = MagicMock(side_effect=AssertionError("called Azure"))
    monkeypatch.setattr("azure.mgmt.containerservice.ContainerServiceClient", boom)
    monkeypatch.setattr("azure.mgmt.storage.StorageManagementClient", boom)
    monkeypatch.setattr("azure.storage.blob.BlobServiceClient", boom)
    provider = AzureProvider(TENANT, "app", "", SUBSCRIPTION, credential=object())
    storage = SimpleNamespace(name="data", access_tier="Hot", creation_time=None, tags=None)

    assert await provider._get_aks_credentials("cluster", "rg") is None
    assert await provider.scan_azure_storage_accounts({}) == []
    assert await provider.scan_azure_file_shares({}) == []
    assert await provider._detect_storage_account_never_used(storage, {}) is None
    assert await provider._detect_soft_deleted_blobs_accumulated(storage, {}) is None
    assert await provider._detect_blob_old_versions_accumulated(storage, {}) is None
    assert await provider._detect_blobs_hot_tier_unused(storage, {}) == []
    boom.assert_not_called()
    assert provider.blocked_checks == {"aks_workloads", "storage_accounts", "file_shares"}
    note = tasks._blocked_checks_note(provider)
    assert note is not None and "storage accounts" in note


@pytest.fixture
async def scan(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> Scan:
    tenant = await make_tenant(db_session, "a@example.com")
    account = tenant.account
    account.provider = "azure"
    account.account_identifier = SUBSCRIPTION
    account.connection_method = "app_consent"
    account.credentials_encrypted = None
    account.role_arn = None
    account.external_id = CODE
    account.azure_tenant_id = TENANT
    account.azure_principal_id = PRINCIPAL
    account.regions = ["westeurope"]
    row = Scan(cloud_account_id=account.id)
    db_session.add(row)
    await db_session.commit()

    @asynccontextmanager
    async def session() -> Any:
        yield db_session

    monkeypatch.setattr(tasks, "AsyncSessionLocal", session)
    monkeypatch.setattr(tasks, "send_scan_summary_email", MagicMock())
    monkeypatch.setattr(tasks, "current_fx_rates", AsyncMock(return_value=FX))
    # The controls have their own tests: here, two that found nothing.
    monkeypatch.setattr("app.checks.azure.scan.run_azure_controls", two_controls)
    return row


async def two_controls(*_args: Any, on_control: Any, **_kwargs: Any) -> EngineRunResult:
    runs = [ControlRun(name, ControlRunStatus.PASSED) for name in ("AZ-01", "AZ-02")]
    for run in runs:
        await on_control(run)
    return EngineRunResult(runs=runs)


async def test_scan_stops_when_the_code_is_gone(
    azure: FakeAzure, scan: Scan, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    read = AsyncMock(return_value=[])
    monkeypatch.setattr(AzureProvider, "scan_all_resources", read)

    await tasks._scan_cloud_account_async(MagicMock(), scan.id, scan.cloud_account_id)

    read.assert_not_awaited()
    assert scan.status == "failed"
    account = await db_session.get(tasks.CloudAccount, scan.cloud_account_id)
    assert account is not None
    assert (account.connection_status, account.scheduled_scan_enabled) == ("error", False)
    entry = (await db_session.execute(select(AuditLog))).scalar_one()
    assert (entry.action, entry.actor) == ("cloud_account.verification_failed", "system:scan")


async def test_progress_moves_during_a_region(
    azure: FakeAzure, scan: Scan, monkeypatch: pytest.MonkeyPatch
) -> None:
    azure.deploy(CODE)
    checks = ("scan_unattached_volumes", "scan_unassigned_ips", "scan_orphaned_snapshots")

    async def check(self: AzureProvider, region: str) -> list[Any]:
        return []

    for name in checks:
        monkeypatch.setattr(AzureProvider, name, check)

    async def scan_all(self: AzureProvider, region: str, *_a: Any, **_k: Any) -> list[Any]:
        for name in checks:
            await getattr(self, name)(region)
        return []

    monkeypatch.setattr(AzureProvider, "scan_all_resources", scan_all)
    monkeypatch.setattr(tasks.AzureScanProgress, "MIN_SECONDS_BETWEEN_REPORTS", 0)
    monkeypatch.setattr(tasks, "AzureInventoryScanner", MagicMock(side_effect=RuntimeError("off")))
    task = MagicMock()

    await tasks._scan_cloud_account_async(task, scan.id, scan.cloud_account_id)

    reports = [call.kwargs["meta"] for call in task.update_state.call_args_list]
    assert [r["current_step"] for r in reports] == [
        "1 of 28 checks done",
        "2 of 28 checks done",
        *(f"westeurope: {done} checks done" for done in range(4)),
    ]
    percents = [r["percent"] for r in reports]
    assert percents == sorted(percents) and percents[-1] <= 95
    assert all({"elapsed_seconds", "resources_found"} <= set(r) for r in reports)


async def test_scan_says_what_it_did_not_check(
    azure: FakeAzure, scan: Scan, monkeypatch: pytest.MonkeyPatch
) -> None:
    azure.deploy(CODE)

    async def scan_all(self: AzureProvider, *_a: Any, **_k: Any) -> list[Any]:
        self.is_blocked("storage_accounts")
        return []

    refused = [
        ControlRun(f"AZ-{n:02d}", ControlRunStatus.FAILED, error="AuthorizationFailed" * 2)
        for n in range(1, 21)
    ]
    controls = AsyncMock(return_value=EngineRunResult(runs=refused))
    monkeypatch.setattr("app.checks.azure.scan.run_azure_controls", controls)
    monkeypatch.setattr(AzureProvider, "scan_all_resources", scan_all)
    monkeypatch.setattr(tasks, "AzureInventoryScanner", MagicMock(side_effect=RuntimeError("off")))

    await tasks._scan_cloud_account_async(MagicMock(), scan.id, scan.cloud_account_id)

    assert scan.status == "completed"
    message = scan.error_message or ""
    # Both notes, within the 500 characters of the column.
    assert "AZ-01 (AuthorizationFailed" in message and "storage accounts" in message
    assert len(message) <= 500
    # The controls sign in with CutCosts' own credential, on this subscription only.
    session = controls.await_args.args[3]
    assert isinstance(session.credential, FakeCredential)
    assert session.subscription_id == SUBSCRIPTION


async def test_score_and_findings_do_not_wait_for_the_legacy_checks(
    azure: FakeAzure, scan: Scan, monkeypatch: pytest.MonkeyPatch
) -> None:
    azure.deploy(CODE)
    order: list[str] = []

    async def controls(*_a: Any, on_control: Any, **_k: Any) -> EngineRunResult:
        run = ControlRun("AZ-09", ControlRunStatus.PASSED, findings=3)
        await on_control(run)
        return EngineRunResult(runs=[run])

    async def score(*_a: Any, **_k: Any) -> None:
        order.append("score")

    async def scan_all(self: AzureProvider, *_a: Any, **_k: Any) -> list[Any]:
        order.append("legacy")
        return []

    monkeypatch.setattr("app.checks.azure.scan.run_azure_controls", controls)
    monkeypatch.setattr(tasks, "refresh_health_score_safely", score)
    monkeypatch.setattr(AzureProvider, "scan_all_resources", scan_all)
    monkeypatch.setattr(AzureProvider, "get_available_regions", AsyncMock(return_value=["a", "b"]))
    monkeypatch.setattr(tasks, "AzureInventoryScanner", MagicMock(side_effect=RuntimeError("off")))
    task = MagicMock()

    await tasks._scan_cloud_account_async(task, scan.id, scan.cloud_account_id)

    assert order[:2] == ["score", "legacy"] and order.count("score") == 1
    reports = [call.kwargs["meta"] for call in task.update_state.call_args_list]
    # The link to the findings stays on screen while the legacy checks run.
    assert {report["findings_found"] for report in reports if report["percent"] >= 20} == {3}
