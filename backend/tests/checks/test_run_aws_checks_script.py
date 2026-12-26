"""The manual verification script: errors surface, secret values never print."""

import argparse
import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest

from tests.checks.aws_fakes import FakeAws, no_prices

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "run_aws_checks.py"
SECRET = "fake-trap-password-not-real"
POSTURE = ["AWS-06", "AWS-07", "AWS-08", "AWS-09", "AWS-10", "AWS-11", "AWS-12"]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("run_aws_checks", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_account() -> FakeAws:
    report = (
        b"user,arn,user_creation_time,password_enabled,password_last_used,mfa_active,"
        b"access_key_1_active,access_key_1_last_rotated,access_key_2_active,"
        b"access_key_2_last_rotated\n"
        b"<root_account>,arn:aws:iam::123456789012:root,2020-01-01T00:00:00+00:00,"
        b"not_supported,N/A,true,false,N/A,false,N/A"
    )
    arn = "arn:aws:lambda:eu-north-1:123456789012:function:trap"
    return (
        FakeAws()
        .on("sts", "get_caller_identity", {"Account": "123456789012"})
        .on("iam", "generate_credential_report", {"State": "COMPLETE"})
        .on("iam", "get_credential_report", {"Content": report})
        .on("iam", "list_users", {"Users": []})
        .on("cloudtrail", "describe_trails", {"trailList": []})
        # GuardDuty left undescribed: AWS-10 must show as an error, not as clean.
        .on("ec2", "describe_volumes", {"Volumes": []})
        .on("rds", "describe_db_instances", {"DBInstances": []})
        .on("pricing", "get_products", no_prices())
        .on("lambda", "list_functions", {"Functions": [{"FunctionArn": arn}]})
        .on(
            "lambda",
            "get_function_configuration",
            {
                "FunctionName": "trap",
                "FunctionArn": arn,
                "Environment": {"Variables": {"DB_PASSWORD": SECRET}},
            },
        )
    )


async def test_script_reports_errors_and_never_prints_values(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    module = _load()
    aws = _fake_account()

    async def fake_session(args: argparse.Namespace) -> FakeAws:
        return aws

    monkeypatch.setattr(module, "_session", fake_session)
    args = argparse.Namespace(regions="eu-north-1", only=POSTURE, account_name=None, json=True)

    code = await module.main(args)
    output = capsys.readouterr().out
    results = {r["control"]: r for r in json.loads(output)["results"]}

    assert code == 1
    assert results["AWS-10"]["status"] == "error"
    assert results["AWS-06"]["status"] == "clean"
    assert results["AWS-09"]["status"] == "findings"
    assert results["AWS-12"]["findings"][0]["evidence"]["variables"] == [
        {"name": "DB_PASSWORD", "pattern": "name:password"}
    ]
    assert SECRET not in output
