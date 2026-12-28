"""Run the 20 Azure controls against a real subscription and print what they find.

Manual verification tool for V1-10: no database, no Celery, nothing stored.
Read-only: the controls only read (the single POST is the Cost Management query).

    # with your own "az login"
    python scripts/run_azure_checks.py --subscription <id>

    # the way production does: the CutCosts application and its read-only role.
    # Needs CUTCOSTS_AZURE_CLIENT_ID and CUTCOSTS_AZURE_CERTIFICATE_PATH.
    python scripts/run_azure_checks.py --subscription <id> --app-tenant <tenant id>

    # compare with the test resources of testing/azure/terraform/batch5.tf
    terraform -chdir=../testing/azure/terraform output -json b5_expected > expected.json
    python scripts/run_azure_checks.py --subscription <id> --expected expected.json --ignore-ages

Exit code 1 if a control failed to run, or if the result is not the expected one.
"""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import timedelta
from pathlib import Path
from typing import Any

# The app settings refuse to load without these. Placeholders only: this
# script touches neither the database, Redis nor any CutCosts secret.
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://unused:unused@localhost/unused")
for _name in ("REDIS_URL", "CELERY_BROKER_URL", "CELERY_RESULT_BACKEND"):
    os.environ.setdefault(_name, "redis://localhost:6379/0")
for _name in ("SECRET_KEY", "JWT_SECRET_KEY"):
    os.environ.setdefault(_name, uuid.uuid4().hex)
if "ENCRYPTION_KEY" not in os.environ:
    from cryptography.fernet import Fernet

    os.environ["ENCRYPTION_KEY"] = Fernet.generate_key().decode()

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from azure.core.credentials import AccessToken  # noqa: E402

from app.checks.azure import AZURE_CHECKS, legacy_adapter, storage, waste  # noqa: E402
from app.checks.azure.scan import azure_session  # noqa: E402
from app.checks.engine import CheckContext, FindingDraft  # noqa: E402
from app.providers.azure import AzureProvider  # noqa: E402
from app.providers.azure_session import app_credential  # noqa: E402


class CliCredential:
    """Token of "az login" for one subscription.

    ``AzureCliCredential`` follows the default account of "az", which can belong
    to another company when several accounts are signed in.
    """

    def __init__(self, subscription_id: str) -> None:
        self._command = ["az", "account", "get-access-token", "--output", "json"]
        self._command += ["--subscription", subscription_id]
        self._token: AccessToken | None = None

    def get_token(self, *_scopes: str, **_options: Any) -> AccessToken:
        if self._token is None or self._token.expires_on < time.time() + 300:
            result = subprocess.run(self._command, capture_output=True, text=True, check=False)
            if result.returncode:
                raise SystemExit("az cannot sign in to this subscription: run az login")
            answer = json.loads(result.stdout)
            self._token = AccessToken(answer["accessToken"], int(answer["expires_on"]))
        return self._token


def _session(args: argparse.Namespace) -> Any:
    credential: Any = (
        app_credential(args.app_tenant) if args.app_tenant else CliCredential(args.subscription)
    )
    provider = AzureProvider(
        tenant_id=args.app_tenant or "",
        client_id="",
        client_secret="",
        subscription_id=args.subscription,
        resource_groups=args.resource_groups,
        credential=credential,
    )
    return azure_session(provider)


def ignore_ages() -> None:
    """Report fresh test resources too. Only here: production keeps its limits."""
    storage.MAX_KEY_AGE = timedelta(0)
    legacy_adapter.MIN_DETACHED_DAYS = 0
    waste.MIN_SNAPSHOT_AGE_DAYS = 0
    waste.UnattachedDisk.rules = {"min_age_days": 0}
    waste.SnapshotWithoutSource.rules = {"min_age_days": 0}


def _as_dict(draft: FindingDraft) -> dict[str, Any]:
    fix = draft.fix_guidance
    return {
        "resource_type": draft.resource.resource_type,
        "resource_id": draft.resource.resource_id,
        "region": draft.resource.region,
        "severity": draft.severity.value if draft.severity else None,
        "monthly_cost": f"{draft.monthly_cost.amount} {draft.monthly_cost.currency}",
        "monthly_saving": f"{draft.monthly_saving.amount} {draft.monthly_saving.currency}",
        "evidence": draft.evidence,
        "fix": {"summary_fr": fix.summary_fr, "cli": fix.cli, "reversible": fix.reversible},
    }


async def run_controls(context: CheckContext, only: list[str] | None) -> list[dict[str, Any]]:
    report = []
    for check in (cls() for cls in AZURE_CHECKS if not only or cls.spec.id in only):
        entry: dict[str, Any] = {"control": check.spec.id, "title": check.spec.title_fr}
        try:
            drafts = await check.run(context)
            entry["status"] = "findings" if drafts else "clean"
        except Exception as exc:  # noqa: BLE001 - reported, never shown as clean
            drafts = list(getattr(exc, "partial", ()))
            entry |= {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
        entry["findings"] = [_as_dict(draft) for draft in drafts]
        report.append(entry)
    return sorted(report, key=lambda item: str(item["control"]))


def differences(report: list[dict[str, Any]], expected: dict[str, Any]) -> list[str]:
    """What a control missed, and what it should not have reported."""
    found = {
        entry["control"]: {finding["resource_id"] for finding in entry["findings"]}
        for entry in report
    }
    problems = []
    for control, ids in expected["reported"].items():
        missing = (
            {i.lower() for i in ids} - found.get(control, set()) if control in found else set()
        )
        problems += [f"{control} n'a pas signalé {i}" for i in sorted(missing)]
    for control, ids in expected["clean"].items():
        wrong = {i.lower() for i in ids} & found.get(control, set())
        problems += [f"{control} a signalé à tort {i}" for i in sorted(wrong)]
    return problems


async def main(args: argparse.Namespace) -> int:
    if args.ignore_ages:
        ignore_ages()
    context = CheckContext(
        organization_id=uuid.uuid4(),
        cloud_account_id=uuid.uuid4(),
        provider="azure",
        account_identifier=args.subscription,
        account_name=args.account_name or args.subscription,
        billing_currency="EUR",
        session=_session(args),
    )
    report = await run_controls(context, args.only)
    expected = json.loads(Path(args.expected).read_text()) if args.expected else None
    problems = differences(report, expected) if expected else []

    if args.json:
        print(json.dumps({"results": report, "differences": problems}, indent=2, default=str))
    else:
        for item in report:
            count = len(item["findings"])
            label = "OK" if item["status"] == "clean" else f"{count} constat(s)"
            if item["status"] == "error":
                label = f"ERREUR, {count} constat(s) partiels"
            print(f"[{label}] {item['control']} {item['title']} {item.get('error', '')}".rstrip())
            for finding in item["findings"]:
                print(
                    f"    - {finding['resource_id']}\n      coût {finding['monthly_cost']}, "
                    f"économie {finding['monthly_saving']} "
                    f"({finding['evidence'].get('cost', {}).get('status')})"
                )
                print(f"      {finding['fix']['cli']}")
        if expected:
            print("\nConforme aux ressources de test." if not problems else "\nÉcarts :")
            for problem in problems:
                print(f"  - {problem}")
    return 1 if problems or any(i["status"] == "error" for i in report) else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--subscription", required=True, help="Subscription id")
    parser.add_argument("--app-tenant", help="Sign in as the CutCosts application in this tenant")
    parser.add_argument("--resource-groups", nargs="*", help="Limit to these resource groups")
    parser.add_argument("--only", nargs="*", help="Control ids, e.g. AZ-03 AZ-12")
    parser.add_argument("--account-name", help="Used to deduce the environment")
    parser.add_argument("--expected", help="JSON of the b5_expected Terraform output")
    parser.add_argument("--ignore-ages", action="store_true", help="Report fresh resources too")
    parser.add_argument("--json", action="store_true", help="Full JSON output")
    sys.exit(asyncio.run(main(parser.parse_args())))
