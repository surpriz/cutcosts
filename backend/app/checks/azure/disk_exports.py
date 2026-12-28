"""AZ-02 - Disk or snapshot with an active export link.

Default severity medium: whoever holds the link downloads the whole disk
without signing in. The link is secret and expires, which is why this is not
critical like a public AWS snapshot (Azure has no such thing as a public one).
"""

from typing import Any

from app.checks.azure.common import (
    AzureCheck,
    iac,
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

EXPORTED_STATES = frozenset({"ActiveSAS", "ActiveSASFrozen"})


class DiskExportLink(AzureCheck):
    spec = security_spec(
        "AZ-02",
        "Disk or snapshot with an active download link",
        "Disque ou snapshot avec un lien de téléchargement actif",
        FindingCategory.PUBLIC_EXPOSURE,
        Severity.MEDIUM,
    )
    required_actions = ("Microsoft.Compute/disks/read", "Microsoft.Compute/snapshots/read")

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        azure, inventory = self.caller(context), self.inventory(context)
        drafts = []
        for kind, command in (("disks", "disk"), ("snapshots", "snapshot")):
            for item in await inventory.resources(azure, kind):
                if properties(item).get("diskState") in EXPORTED_STATES:
                    drafts.append(await self._draft(context, item, command))
        return drafts

    async def _draft(
        self, context: CheckContext, item: dict[str, Any], command: str
    ) -> FindingDraft:
        name, group = str(item["name"]), resource_group(item["id"])
        cost = await self.billed(context, item["id"])
        kind_fr = "disque" if command == "disk" else "snapshot"
        block = "azurerm_managed_disk" if command == "disk" else "azurerm_snapshot"
        return FindingDraft(
            resource=resource_ref(item, f"azure_{command}"),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={
                "disk_state": properties(item)["diskState"],
                "size_gb": properties(item).get("diskSizeGB"),
                "network_access_policy": properties(item).get("networkAccessPolicy"),
                "cost": cost.basis,
            },
            fix_guidance=FixGuidance(
                summary_en=f"Revoke the download link of {command} {name}.",
                summary_fr=f"Révoquer le lien de téléchargement du {kind_fr} {name}.",
                why_en=(
                    "Someone created a link to download this disk. Until it expires, anyone "
                    "who holds it copies all the data without signing in."
                ),
                why_fr=(
                    "Quelqu'un a créé un lien pour télécharger ce disque. Tant qu'il n'a pas "
                    "expiré, quiconque le détient copie toutes les données sans se connecter."
                ),
                cli=(
                    f"az {command} revoke-access --name {q(name)} --resource-group {q(group)} "
                    f"--subscription {q(context.account_identifier)}"
                ),
                iac=iac(
                    f'# In {block}, to forbid new links\nnetwork_access_policy = "DenyAll"',
                    f"// In Microsoft.Compute/{command}s, to forbid new links\n"
                    "properties: {\n  networkAccessPolicy: 'DenyAll'\n"
                    "  publicNetworkAccess: 'Disabled'\n}",
                ),
                downtime_risk=DowntimeRisk.LOW,
                reversible=True,
                prerequisites=["Check that no copy, migration or backup is using the link now."],
                docs_url="https://learn.microsoft.com/azure/virtual-machines/disks-restrict-import-export-overview",
            ),
        )
