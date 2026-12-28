"""The manual Azure verification script: errors surface, values never print."""

import argparse
import importlib.util
import json
from pathlib import Path

import pytest

from tests.checks.azure_fakes import SUBSCRIPTION, FakeAzure, error, resource

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run_azure_checks.py"
SECRET = "fake-trap-password-not-real"
APPS, ACI = "Microsoft.App/containerApps", "Microsoft.ContainerInstance/containerGroups"


async def test_script_compares_reports_errors_and_never_prints_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    spec = importlib.util.spec_from_file_location("run_azure_checks", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    env = [{"name": "DB_PASSWORD", "value": SECRET}]
    group = resource(ACI, "Trap", containers=[{"properties": {"environmentVariables": env}}])
    azure = FakeAzure().provide(ACI, [group]).provide(APPS, []).provide("Microsoft.App/jobs", [])
    azure.provide("Microsoft.Insights/diagnosticSettings", error(403, "AuthorizationFailed"))
    monkeypatch.setattr(module, "_session", lambda _args: azure.session())

    expected = tmp_path / "expected.json"
    expected.write_text(
        json.dumps({"reported": {"AZ-12": [group["id"], "/missing"]}, "clean": {"AZ-12": []}})
    )
    args = argparse.Namespace(
        subscription=SUBSCRIPTION,
        app_tenant=None,
        resource_groups=None,
        only=["AZ-09", "AZ-12"],
        account_name=None,
        expected=str(expected),
        ignore_ages=False,
        json=True,
    )
    assert await module.main(args) == 1
    output = capsys.readouterr().out
    answer = json.loads(output)
    assert [r["status"] for r in answer["results"]] == ["error", "findings"]
    assert answer["differences"] == ["AZ-12 n'a pas signalé /missing"]
    assert SECRET not in output
