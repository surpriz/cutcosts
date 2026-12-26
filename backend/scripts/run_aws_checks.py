"""Run the native AWS controls against a real account and print what they find.

Manual verification tool for V0-11: no database, no Celery, nothing stored.
Read-only: the controls only call Describe/Get/List APIs (plus
iam:GenerateCredentialReport, which builds the read-only report).

    # with a local AWS profile
    python scripts/run_aws_checks.py --profile cutcosts-test --regions eu-north-1

    # the way production will: assume the CutCosts read-only role
    CUTCOSTS_EXTERNAL_ID=... python scripts/run_aws_checks.py --profile me \\
        --role-arn arn:aws:iam::123456789012:role/CutCostsReadOnlyRole --regions eu-north-1

    python scripts/run_aws_checks.py --profile me --only AWS-12 --json

Exit code 1 if any control failed to run (a failed control is never "clean").
"""

import argparse
import asyncio
import json
import os
import sys
import uuid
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

import aioboto3  # noqa: E402

from app.checks.aws import AWS_CHECKS  # noqa: E402
from app.checks.aws.client import AWS_CONFIG  # noqa: E402
from app.checks.engine import CheckContext, FindingDraft  # noqa: E402


async def _session(args: argparse.Namespace) -> Any:
    base = aioboto3.Session(profile_name=args.profile)
    if not args.role_arn:
        return base
    external_id = os.environ.get("CUTCOSTS_EXTERNAL_ID")
    if not external_id:
        raise SystemExit("Set CUTCOSTS_EXTERNAL_ID to assume the role.")
    async with base.client("sts") as sts:
        response = await sts.assume_role(
            RoleArn=args.role_arn,
            RoleSessionName="cutcosts-manual-check",
            ExternalId=external_id,
            DurationSeconds=3600,
        )
    creds = response["Credentials"]
    return aioboto3.Session(
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
    )


def _as_dict(control_id: str, draft: FindingDraft) -> dict[str, Any]:
    return {
        "control": control_id,
        "resource_type": draft.resource.resource_type,
        "resource_id": draft.resource.resource_id,
        "region": draft.resource.region,
        "severity": draft.severity.value if draft.severity else None,
        "monthly_cost": f"{draft.monthly_cost.amount} {draft.monthly_cost.currency}",
        "evidence": draft.evidence,
        "fix": {
            "summary_fr": draft.fix_guidance.summary_fr,
            "cli": draft.fix_guidance.cli,
            "downtime_risk": draft.fix_guidance.downtime_risk.value,
            "reversible": draft.fix_guidance.reversible,
        },
    }


async def main(args: argparse.Namespace) -> int:
    session = await _session(args)
    async with session.client("sts", config=AWS_CONFIG) as sts:
        account_id = (await sts.get_caller_identity())["Account"]
    regions = tuple(r.strip() for r in args.regions.split(",") if r.strip())
    if not regions:
        async with session.client("ec2", region_name="us-east-1", config=AWS_CONFIG) as ec2:
            answer = await ec2.describe_regions()
        regions = tuple(sorted(r["RegionName"] for r in answer.get("Regions", [])))

    context = CheckContext(
        organization_id=uuid.uuid4(),
        cloud_account_id=uuid.uuid4(),
        provider="aws",
        account_identifier=account_id,
        account_name=args.account_name or account_id,
        billing_currency="USD",
        regions=regions,
        session=session,
    )

    checks = [cls() for cls in AWS_CHECKS if not args.only or cls.spec.id in args.only]
    report: list[dict[str, Any]] = []
    failed = False
    for check in checks:
        spec = check.spec
        try:
            drafts = await check.run(context)
        except Exception as exc:  # noqa: BLE001 - reported, never shown as clean
            failed = True
            report.append(
                {
                    "control": spec.id,
                    "status": "error",
                    "error": type(exc).__name__,
                    "message": str(exc)[:300],
                    "findings": [_as_dict(spec.id, d) for d in getattr(exc, "partial", ())],
                }
            )
            continue
        report.append(
            {
                "control": spec.id,
                "title": spec.title_fr,
                "default_severity": spec.default_severity.value,
                "status": "findings" if drafts else "clean",
                "findings": [_as_dict(spec.id, d) for d in drafts],
            }
        )

    if args.json:
        print(json.dumps({"account": account_id, "results": report}, indent=2, default=str))
    else:
        print(f"Compte {account_id} - régions: {', '.join(context.regions) or 'toutes'}\n")
        for item in report:
            if item["status"] == "error":
                print(f"[ERREUR] {item['control']}: {item['error']} - {item['message']}")
            else:
                count = len(item["findings"])
                label = "OK" if count == 0 else f"{count} constat(s)"
                print(f"[{label}] {item['control']} {item['title']}")
            for finding in item["findings"]:
                print(
                    f"    - {finding['resource_type']} {finding['resource_id']}"
                    f" ({finding['region'] or 'global'}) coût {finding['monthly_cost']}"
                )
                print(f"      preuve: {json.dumps(finding['evidence'], default=str)}")
    return 1 if failed else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", help="Local AWS profile (default chain if omitted)")
    parser.add_argument("--role-arn", help="CutCosts read-only role to assume")
    parser.add_argument("--regions", default="", help="Comma-separated; empty = all enabled")
    parser.add_argument("--only", nargs="*", help="Control ids, e.g. AWS-06 AWS-12")
    parser.add_argument("--account-name", help="Used to deduce the environment")
    parser.add_argument("--json", action="store_true", help="Full JSON output")
    sys.exit(asyncio.run(main(parser.parse_args())))
