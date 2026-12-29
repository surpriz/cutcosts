"""Storage accounts: AZ-01 (public containers) and AZ-08 (old access keys).

AZ-01, default severity critical: anyone on the Internet reads the blobs
without signing in, and public containers are searched for around the clock.
Reported only when the account allows it, its network is open and at least one
container is public: the account setting alone exposes nothing.

AZ-08, default severity medium: an account key opens everything in the account
and never expires. The older it is, the more places it has been copied to.
Only the creation dates of the keys are read, never the keys.
"""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from app.checks.azure.common import (
    AzureCheck,
    iac,
    one_line,
    properties,
    q,
    resource_group,
    resource_ref,
    security_spec,
)
from app.checks.engine.base import CheckContext, FindingDraft
from app.domain.enums import DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

MAX_KEY_AGE = timedelta(days=90)
MAX_LISTED_CONTAINERS = 50
STORAGE_ACCOUNT = "storage_account"
# The account has no blob service (file shares only): nothing can be public.
NO_BLOB_SERVICE = ("FeatureNotSupportedForAccount", "OperationNotAllowedOnKind")

Clock = Callable[[], datetime]


def parse_date(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


class PublicBlobContainer(AzureCheck):
    spec = security_spec(
        "AZ-01",
        "Public storage container",
        "Conteneur de stockage public",
        FindingCategory.PUBLIC_EXPOSURE,
        Severity.CRITICAL,
    )
    required_actions = (
        "Microsoft.Storage/storageAccounts/read",
        "Microsoft.Storage/storageAccounts/blobServices/containers/read",
    )

    @staticmethod
    def _may_be_public(account: dict[str, Any]) -> bool:
        settings = properties(account)
        return (
            # Missing on older accounts, where it means "allowed".
            settings.get("allowBlobPublicAccess") is not False
            and str(settings.get("publicNetworkAccess", "Enabled")) == "Enabled"
            and str((settings.get("networkAcls") or {}).get("defaultAction", "Allow")) == "Allow"
        )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        azure = self.caller(context)
        drafts = []
        for account in await self.inventory(context).resources(azure, "storage_accounts"):
            if not self._may_be_public(account):
                continue
            containers = await azure.list_all(
                f"{account['id']}/blobServices/default/containers",
                "2023-05-01",
                absent=NO_BLOB_SERVICE,
            )
            public = {
                str(container["name"]): str(properties(container)["publicAccess"])
                for container in containers or []
                if properties(container).get("publicAccess") in ("Blob", "Container")
            }
            if public:
                drafts.append(await self._draft(context, account, public))
        return drafts

    async def _draft(
        self, context: CheckContext, account: dict[str, Any], public: dict[str, str]
    ) -> FindingDraft:
        name, group = str(account["name"]), resource_group(account["id"])
        cost = await self.billed(context, account["id"])
        listed = ", ".join(sorted(public)[:5]) + (", ..." if len(public) > 5 else "")
        return FindingDraft(
            resource=resource_ref(account, STORAGE_ACCOUNT),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={
                "public_containers": dict(sorted(public.items())[:MAX_LISTED_CONTAINERS]),
                "public_container_count": len(public),
                "cost": cost.basis,
            },
            fix_guidance=FixGuidance(
                summary_en=f"Turn off public access on storage account {name} ({listed}).",
                summary_fr=f"Couper l'accès public du compte de stockage {name} ({listed}).",
                why_en=(
                    "Anyone who knows or guesses the address reads these files without signing "
                    'in. With the "Container" level, they can also list every file.'
                ),
                why_fr=(
                    "Quiconque connaît ou devine l'adresse lit ces fichiers sans se connecter. "
                    "Avec le niveau « Container », il peut aussi lister tous les fichiers."
                ),
                cli=(
                    f"az storage account update --name {q(name)} --resource-group {q(group)} "
                    f"--subscription {q(context.account_identifier)} "
                    "--allow-blob-public-access false"
                ),
                iac=iac(
                    "# In azurerm_storage_account\nallow_nested_items_to_be_public = false",
                    "// In Microsoft.Storage/storageAccounts\n"
                    "properties: {\n  allowBlobPublicAccess: false\n}",
                ),
                downtime_risk=DowntimeRisk.MEDIUM,
                reversible=True,
                prerequisites=[
                    "Check that no website or application reads these files anonymously. "
                    "If one does, serve them through a CDN or signed links first."
                ],
                docs_url="https://learn.microsoft.com/azure/storage/blobs/anonymous-read-access-prevent",
            ),
        )


class OldStorageKey(AzureCheck):
    spec = security_spec(
        "AZ-08",
        "Storage account key older than 90 days",
        "Clé de compte de stockage de plus de 90 jours",
        FindingCategory.IAM_HYGIENE,
        Severity.MEDIUM,
    )
    required_actions = ("Microsoft.Storage/storageAccounts/read",)

    def __init__(self, now: Clock = lambda: datetime.now(UTC)) -> None:
        self._now = now

    def _old_keys(self, account: dict[str, Any]) -> dict[str, int]:
        """Age in days of each key past the limit."""
        settings = properties(account)
        dates = settings.get("keyCreationTime") or {}
        ages = {}
        for key in ("key1", "key2"):
            # No date: the key was never renewed since the account exists.
            created = parse_date(dates.get(key) or settings.get("creationTime"))
            if created and self._now() - created > MAX_KEY_AGE:
                ages[key] = (self._now() - created).days
        return ages

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        drafts = []
        for account in await self.inventory(context).resources(
            self.caller(context), "storage_accounts"
        ):
            if properties(account).get("allowSharedKeyAccess") is False:
                continue  # the keys open nothing
            ages = self._old_keys(account)
            if ages:
                drafts.append(await self._draft(context, account, ages))
        return drafts

    async def _draft(
        self, context: CheckContext, account: dict[str, Any], ages: dict[str, int]
    ) -> FindingDraft:
        name, group = str(account["name"]), resource_group(account["id"])
        cost = await self.billed(context, account["id"])
        renew = " && ".join(
            f"az storage account keys renew --account-name {q(name)} --resource-group {q(group)} "
            f"--subscription {q(context.account_identifier)} "
            f"--key {'primary' if key == 'key1' else 'secondary'}"
            for key in sorted(ages)
        )
        oldest = max(ages.values())
        return FindingDraft(
            resource=resource_ref(account, STORAGE_ACCOUNT),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={"key_age_days": ages, "cost": cost.basis},
            fix_guidance=FixGuidance(
                summary_en=f"Renew the access keys of storage account {name} ({oldest} days old).",
                summary_fr=(
                    f"Renouveler les clés d'accès du compte de stockage {name} "
                    f"({oldest} jours)."
                ),
                why_en=(
                    "An account key opens every file of the account and never expires. "
                    "A copy left in an old script or on a former employee's laptop still works."
                ),
                why_fr=(
                    "Une clé de compte ouvre tous les fichiers du compte et n'expire jamais. "
                    "Une copie restée dans un vieux script ou sur le poste d'un ancien salarié "
                    "fonctionne toujours."
                ),
                cli=renew,
                iac=iac(
                    "# In azurerm_storage_account, once every application signs in with Entra ID\n"
                    "shared_access_key_enabled = false",
                    "// In Microsoft.Storage/storageAccounts, once every application signs in "
                    "with Entra ID\nproperties: {\n  allowSharedKeyAccess: false\n}",
                ),
                downtime_risk=DowntimeRisk.HIGH,
                reversible=False,
                prerequisites=[
                    "Renew one key at a time: move every application to the other key first. "
                    "A renewed key stops working at once.",
                    f"Better: sign in with Entra ID and turn the keys of {one_line(name)} off.",
                ],
                docs_url="https://learn.microsoft.com/azure/storage/common/storage-account-keys-manage",
            ),
        )
