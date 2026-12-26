"""IAM hygiene: AWS-06, AWS-07, AWS-08.

Default severity of each control:
- AWS-06 critical: whoever holds the root password owns the account, bills
  included, and no IAM policy can restrict the root user.
- AWS-07 high: a console password alone falls to phishing or password reuse,
  and gives the attacker every right of the user.
- AWS-08 medium: long-lived keys are the credential that leaks most; an old or
  unused one is exposure with no benefit, but not an opening by itself.
"""

import asyncio
from datetime import datetime, timedelta
from typing import Any

from app.checks.aws.client import AWS_CONFIG, GLOBAL_REGION, Sleeper
from app.checks.aws.common import AwsCheck
from app.checks.aws.helpers import (
    ROOT_USER,
    Clock,
    fetch_credential_report,
    is_true,
    iso,
    parse_aws_datetime,
    q,
    utcnow,
    zero,
)
from app.checks.engine.base import (
    CheckContext,
    CheckFailedError,
    ControlSpec,
    FindingDraft,
    ResourceRef,
    account_resource,
)
from app.domain.enums import ActionType, DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance

IAM_USER_RESOURCE_TYPE = "iam_user"
IAM_ACCESS_KEY_RESOURCE_TYPE = "iam_access_key"

# Root used to sign in within this window counts as "used recently".
ROOT_RECENT_USE_DAYS = 90
ACCESS_KEY_MAX_AGE_DAYS = 90
ACCESS_KEY_MAX_IDLE_DAYS = 90

CREDENTIAL_REPORT_ACTIONS = ("iam:GenerateCredentialReport", "iam:GetCredentialReport")


class RootAccountCheck(AwsCheck):
    spec = ControlSpec(
        id="AWS-06",
        provider="aws",
        title_en="Root account without MFA or used recently",
        title_fr="Compte racine sans MFA ou utilisé récemment",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.IAM_HYGIENE,
        default_severity=Severity.CRITICAL,
    )
    required_actions = CREDENTIAL_REPORT_ACTIONS

    def __init__(self, now: Clock = utcnow, sleep: Sleeper = asyncio.sleep) -> None:
        self._now = now
        self._sleep = sleep

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        rows = await fetch_credential_report(self.spec.id, self.session(context), self._sleep)
        root = next((row for row in rows if row.get("user") == ROOT_USER), None)
        if root is None:
            raise CheckFailedError(self.spec.id, "NoRootRow", "credential report")

        now = self._now()
        reasons: list[str] = []
        mfa_active = is_true(root.get("mfa_active"))
        if not mfa_active:
            reasons.append("no_mfa")
        last_used = parse_aws_datetime(root.get("password_last_used"))
        if last_used and now - last_used <= timedelta(days=ROOT_RECENT_USE_DAYS):
            reasons.append("used_recently")
        active_keys = [n for n in (1, 2) if is_true(root.get(f"access_key_{n}_active"))]
        if active_keys:
            reasons.append("access_keys")
        if not reasons:
            return []

        account = context.account_identifier
        cli_lines = ["aws iam get-account-summary --query SummaryMap.AccountMFAEnabled"]
        if active_keys:
            cli_lines.append(
                "# Root access keys cannot be managed from the CLI: sign in as root, open "
                "'Security credentials' and deactivate, then delete, every access key."
            )
        guidance = FixGuidance(
            summary_en=(
                f"Secure the root user of account {account}: enable MFA, stop using it day "
                "to day and remove its access keys."
            ),
            summary_fr=(
                f"Sécuriser l'utilisateur racine du compte {account} : activer la MFA, ne plus "
                "s'en servir au quotidien et supprimer ses clés d'accès."
            ),
            why_en=(
                "The root user can do anything, including closing the account or running up "
                "the bill, and no IAM policy can limit it. A stolen root password without MFA "
                "is a full takeover."
            ),
            why_fr=(
                "L'utilisateur racine peut tout faire, y compris fermer le compte ou faire "
                "exploser la facture, et aucune politique IAM ne le limite. Un mot de passe "
                "racine volé sans MFA, c'est la prise de contrôle totale."
            ),
            cli="\n".join(cli_lines),
            downtime_risk=DowntimeRisk.NONE,
            reversible=False,
            prerequisites=[
                "Root MFA is enabled from the console, signed in as root "
                "(Account menu > Security credentials > Assign MFA device).",
                "Before deleting a root access key, check in CloudTrail that no script still "
                "uses it.",
            ],
            docs_url="https://docs.aws.amazon.com/IAM/latest/UserGuide/enable-mfa-for-root.html",
        )
        return [
            FindingDraft(
                resource=account_resource(context),
                monthly_cost=zero(context),
                monthly_saving=zero(context),
                evidence={
                    "reasons": reasons,
                    "mfa_active": mfa_active,
                    "password_last_used": iso(last_used),
                    "recent_use_window_days": ROOT_RECENT_USE_DAYS,
                    "active_access_keys": len(active_keys),
                    "source": "iam:GetCredentialReport",
                },
                fix_guidance=guidance,
            )
        ]


class ConsoleUserWithoutMfaCheck(AwsCheck):
    spec = ControlSpec(
        id="AWS-07",
        provider="aws",
        title_en="IAM user with console access and no MFA",
        title_fr="Utilisateur IAM avec accès console et sans MFA",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.IAM_HYGIENE,
        default_severity=Severity.HIGH,
    )
    required_actions = CREDENTIAL_REPORT_ACTIONS

    def __init__(self, sleep: Sleeper = asyncio.sleep) -> None:
        self._sleep = sleep

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        rows = await fetch_credential_report(self.spec.id, self.session(context), self._sleep)
        return [
            self._draft(context, row)
            for row in rows
            if row.get("user") != ROOT_USER
            and is_true(row.get("password_enabled"))
            and not is_true(row.get("mfa_active"))
        ]

    def _draft(self, context: CheckContext, row: dict[str, str]) -> FindingDraft:
        user = row.get("user", "")
        name = q(user)
        serial = q(f"arn:aws:iam::{context.account_identifier}:mfa/{user}-mfa")
        last_used = parse_aws_datetime(row.get("password_last_used"))
        guidance = FixGuidance(
            summary_en=(
                f"Enable MFA for IAM user {user}, or remove its console password if it "
                "does not need the console."
            ),
            summary_fr=(
                f"Activer la MFA pour l'utilisateur IAM {user}, ou supprimer son mot de passe "
                "console s'il n'a pas besoin de la console."
            ),
            why_en=(
                "A console password without MFA is enough to sign in. Phishing or a reused "
                "password gives an attacker this user's rights."
            ),
            why_fr=(
                "Un mot de passe console sans MFA suffit pour se connecter. Un hameçonnage ou "
                "un mot de passe réutilisé donne à un attaquant les droits de cet utilisateur."
            ),
            cli=(
                "# Option 1: virtual MFA device (scan the QR code, then enter two codes)\n"
                f"aws iam create-virtual-mfa-device --virtual-mfa-device-name {q(user + '-mfa')} "
                f"--outfile {q(user + '-mfa.png')} --bootstrap-method QRCodePNG\n"
                f"aws iam enable-mfa-device --user-name {name} --serial-number {serial} "
                "--authentication-code1 <code1> --authentication-code2 <code2>\n"
                "# Option 2: no console needed\n"
                f"aws iam delete-login-profile --user-name {name}"
            ),
            downtime_risk=DowntimeRisk.NONE,
            reversible=True,
            prerequisites=["Tell the user before removing the console password."],
            docs_url="https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_enable.html",
        )
        return FindingDraft(
            resource=ResourceRef(
                resource_id=row.get("arn") or user,
                resource_type=IAM_USER_RESOURCE_TYPE,
                name=user,
                last_activity_at=last_used,
            ),
            monthly_cost=zero(context),
            monthly_saving=zero(context),
            evidence={
                "user": user,
                "password_enabled": True,
                "mfa_active": False,
                "password_last_used": iso(last_used),
                "source": "iam:GetCredentialReport",
            },
            fix_guidance=guidance,
        )


class StaleAccessKeyCheck(AwsCheck):
    spec = ControlSpec(
        id="AWS-08",
        provider="aws",
        title_en="Access key unused or not rotated for over 90 days",
        title_fr="Clé d'accès inutilisée ou non renouvelée depuis plus de 90 jours",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.IAM_HYGIENE,
        default_severity=Severity.MEDIUM,
    )
    required_actions = ("iam:ListUsers", "iam:ListAccessKeys", "iam:GetAccessKeyLastUsed")

    def __init__(self, now: Clock = utcnow) -> None:
        self._now = now

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        now = self._now()
        aws = self.caller()
        session = self.session(context)
        drafts: list[FindingDraft] = []
        async with session.client("iam", region_name=GLOBAL_REGION, config=AWS_CONFIG) as iam:
            for user in await aws.collect(iam, "list_users", "Users"):
                keys = await aws.collect(
                    iam, "list_access_keys", "AccessKeyMetadata", UserName=user["UserName"]
                )
                for key in keys:
                    # An inactive key cannot sign anything: not reported.
                    if key.get("Status") != "Active":
                        continue
                    key_id = key["AccessKeyId"]
                    used = await aws.require(iam, "get_access_key_last_used", AccessKeyId=key_id)
                    last_used = parse_aws_datetime(
                        (used.get("AccessKeyLastUsed") or {}).get("LastUsedDate")
                    )
                    created = parse_aws_datetime(key.get("CreateDate"))
                    draft = self._evaluate(context, now, user, key_id, created, last_used)
                    if draft:
                        drafts.append(draft)
        return drafts

    def _evaluate(
        self,
        context: CheckContext,
        now: datetime,
        user: dict[str, Any],
        key_id: str,
        created: datetime | None,
        last_used: datetime | None,
    ) -> FindingDraft | None:
        reasons: list[str] = []
        reference = last_used or created
        if reference and now - reference > timedelta(days=ACCESS_KEY_MAX_IDLE_DAYS):
            reasons.append("unused" if last_used else "never_used")
        if created and now - created > timedelta(days=ACCESS_KEY_MAX_AGE_DAYS):
            reasons.append("not_rotated")
        if not reasons:
            return None

        user_name = user["UserName"]
        name = q(user_name)
        key = q(key_id)
        if "unused" in reasons or "never_used" in reasons:
            summary_en = f"Deactivate, then delete, the unused access key {key_id} of {user_name}."
            summary_fr = (
                f"Désactiver puis supprimer la clé d'accès inutilisée {key_id} de {user_name}."
            )
            cli = (
                f"aws iam update-access-key --user-name {name} --access-key-id {key} "
                "--status Inactive\n"
                "# After a few days without breakage:\n"
                f"aws iam delete-access-key --user-name {name} --access-key-id {key}"
            )
        else:
            summary_en = f"Rotate the access key {key_id} of {user_name}."
            summary_fr = f"Renouveler la clé d'accès {key_id} de {user_name}."
            cli = (
                f"aws iam create-access-key --user-name {name}\n"
                "# Deploy the new key wherever the old one is used, then:\n"
                f"aws iam update-access-key --user-name {name} --access-key-id {key} "
                "--status Inactive\n"
                f"aws iam delete-access-key --user-name {name} --access-key-id {key}"
            )
        guidance = FixGuidance(
            summary_en=summary_en,
            summary_fr=summary_fr,
            why_en=(
                "Long-lived access keys are the credential that leaks most often (code, "
                "laptops, CI logs). An old or unused key is exposure with no benefit; an IAM "
                "role with temporary credentials is better wherever possible."
            ),
            why_fr=(
                "Les clés d'accès longue durée sont les identifiants qui fuient le plus souvent "
                "(code, ordinateurs, logs de CI). Une clé ancienne ou inutilisée est une "
                "exposition sans contrepartie ; un rôle IAM à identifiants temporaires est "
                "préférable partout où c'est possible."
            ),
            cli=cli,
            downtime_risk=DowntimeRisk.LOW,
            reversible=False,
            prerequisites=[
                "Deactivate first and wait: a deactivated key can be reactivated, a deleted "
                "one cannot.",
                "Check in CloudTrail which application last used the key.",
            ],
            docs_url="https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_access-keys.html",
        )
        return FindingDraft(
            resource=ResourceRef(
                resource_id=key_id,
                resource_type=IAM_ACCESS_KEY_RESOURCE_TYPE,
                name=f"{user_name}/{key_id}",
                last_activity_at=last_used,
            ),
            monthly_cost=zero(context),
            monthly_saving=zero(context),
            evidence={
                "user": user_name,
                "user_arn": user.get("Arn"),
                "access_key_id": key_id,
                "status": "Active",
                "created_at": iso(created),
                "last_used_at": iso(last_used),
                "reasons": reasons,
                "max_age_days": ACCESS_KEY_MAX_AGE_DAYS,
                "max_idle_days": ACCESS_KEY_MAX_IDLE_DAYS,
            },
            fix_guidance=guidance,
        )
