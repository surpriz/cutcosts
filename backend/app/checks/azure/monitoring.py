"""Traces and detection: AZ-09 (activity log) and AZ-10 (Defender for Cloud).

AZ-09, default severity medium. Lower than CloudTrail off on AWS: Azure always
keeps the activity log for 90 days. Beyond that, nothing is left to understand
an incident.

AZ-10, default severity medium: an attack leaves no alert, but nothing is open
because of it. Only the plans of services really used in the subscription are
reported. Defender is a paid service, and the fix says so.
"""

from typing import Any

from app.checks.azure.common import AzureCheck, iac, properties, q, security_spec
from app.checks.azure.inventory import NOT_REGISTERED
from app.checks.azure.pricing import not_billed
from app.checks.engine.base import CheckContext, FindingDraft, account_resource
from app.domain.enums import DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

# Defender plan -> resource types it watches.
PLANS: dict[str, tuple[str, ...]] = {
    "VirtualMachines": ("microsoft.compute/virtualmachines",),
    "StorageAccounts": ("microsoft.storage/storageaccounts",),
    "SqlServers": ("microsoft.sql/servers",),
    "OpenSourceRelationalDatabases": (
        "microsoft.dbforpostgresql/flexibleservers",
        "microsoft.dbformysql/flexibleservers",
    ),
    "AppServices": ("microsoft.web/sites",),
    "KeyVaults": ("microsoft.keyvault/vaults",),
    "Containers": (
        "microsoft.containerservice/managedclusters",
        "microsoft.containerregistry/registries",
    ),
}


class ActivityLogNotExported(AzureCheck):
    spec = security_spec(
        "AZ-09",
        "Activity log not kept beyond 90 days",
        "Journal d'activité non conservé au-delà de 90 jours",
        FindingCategory.LOGGING,
        Severity.MEDIUM,
    )
    required_actions = ("Microsoft.Insights/diagnosticSettings/read",)

    @staticmethod
    def _exports_administration(setting: dict[str, Any]) -> bool:
        values = properties(setting)
        destination = any(
            values.get(name)
            for name in (
                "storageAccountId",
                "workspaceId",
                "eventHubAuthorizationRuleId",
                "marketplacePartnerId",
            )
        )
        return destination and any(
            log.get("enabled")
            and (log.get("category") == "Administrative" or log.get("categoryGroup") == "allLogs")
            for log in values.get("logs") or []
        )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        azure = self.caller(context)
        settings = await azure.require_list(
            f"{azure.session.scope}/providers/Microsoft.Insights/diagnosticSettings",
            "2021-05-01-preview",
        )
        if any(self._exports_administration(setting) for setting in settings):
            return []
        subscription = context.account_identifier
        cost = not_billed(context.billing_currency, "The activity log is free for 90 days")
        return [
            FindingDraft(
                resource=account_resource(context),
                monthly_cost=cost.money,
                monthly_saving=Money.zero(cost.money.currency),
                evidence={
                    "diagnostic_settings": [str(s.get("name")) for s in settings],
                    "cost": cost.basis,
                },
                fix_guidance=FixGuidance(
                    summary_en="Keep the activity log of the subscription beyond 90 days.",
                    summary_fr="Conserver le journal d'activité de l'abonnement plus de 90 jours.",
                    why_en=(
                        "The log says who created, changed or deleted what. Azure erases it after "
                        "90 days, and many break-ins are discovered later than that."
                    ),
                    why_fr=(
                        "Ce journal dit qui a créé, modifié ou supprimé quoi. Azure l'efface après "
                        "90 jours, et beaucoup d'intrusions sont découvertes plus tard."
                    ),
                    cli=(
                        "az monitor diagnostic-settings subscription create "
                        f"--name keep-activity-log --subscription {q(subscription)} "
                        "--location westeurope --workspace <log-analytics-workspace-id> "
                        """--logs '[{"category":"Administrative","enabled":true},"""
                        """{"category":"Security","enabled":true}]'"""
                    ),
                    iac=iac(
                        'resource "azurerm_monitor_diagnostic_setting" "activity" {\n'
                        '  name                       = "keep-activity-log"\n'
                        f'  target_resource_id         = "/subscriptions/{subscription}"\n'
                        "  log_analytics_workspace_id = azurerm_log_analytics_workspace.logs.id\n"
                        '  enabled_log {\n    category = "Administrative"\n  }\n'
                        '  enabled_log {\n    category = "Security"\n  }\n}',
                        "targetScope = 'subscription'\n\n"
                        "param workspaceId string\n\n"
                        "resource activity 'Microsoft.Insights/diagnosticSettings"
                        "@2021-05-01-preview' = {\n  name: 'keep-activity-log'\n  properties: {\n"
                        "    workspaceId: workspaceId\n    logs: [\n"
                        "      { category: 'Administrative', enabled: true }\n"
                        "      { category: 'Security', enabled: true }\n    ]\n  }\n}",
                    ),
                    downtime_risk=DowntimeRisk.NONE,
                    reversible=True,
                    prerequisites=[
                        "Choose where to keep it: a Log Analytics workspace (easy to search) or a "
                        "storage account (cheapest). Set its retention to one year or more.",
                        "Storing the log is billed, usually a few euros a month.",
                    ],
                    docs_url="https://learn.microsoft.com/azure/azure-monitor/platform/activity-log",
                ),
            )
        ]


class DefenderDisabled(AzureCheck):
    spec = security_spec(
        "AZ-10",
        "Defender for Cloud turned off on services in use",
        "Defender for Cloud désactivé sur des services utilisés",
        FindingCategory.LOGGING,
        Severity.MEDIUM,
    )
    required_actions = (
        "Microsoft.Security/pricings/read",
        "Microsoft.Resources/subscriptions/resources/read",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        azure = self.caller(context)
        resources = await azure.require_list(f"{azure.session.scope}/resources", "2021-04-01")
        present: dict[str, int] = {}
        for resource in resources:
            kind = str(resource.get("type")).lower()
            present[kind] = present.get(kind, 0) + 1
        used = {
            plan: sum(present.get(kind, 0) for kind in kinds)
            for plan, kinds in PLANS.items()
            if any(kind in present for kind in kinds)
        }
        if not used:
            return []
        plans = await azure.list_all(
            f"{azure.session.scope}/providers/Microsoft.Security/pricings",
            "2024-01-01",
            absent=NOT_REGISTERED,  # Defender was never opened: everything is off
        )
        enabled = {
            str(plan.get("name"))
            for plan in plans or []
            if properties(plan).get("pricingTier") == "Standard"
        }
        missing = sorted(set(used) - enabled)
        if not missing:
            return []
        return [self._draft(context, missing, used)]

    def _draft(
        self, context: CheckContext, missing: list[str], used: dict[str, int]
    ) -> FindingDraft:
        names, subscription = ", ".join(missing), context.account_identifier
        cost = not_billed(context.billing_currency, "Defender is off")
        return FindingDraft(
            resource=account_resource(context),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={
                "plans_off": {plan: {"resources": used[plan]} for plan in missing},
                "cost": cost.basis,
            },
            fix_guidance=FixGuidance(
                summary_en=f"Turn on Defender for Cloud where it matters ({names}).",
                summary_fr=f"Activer Defender for Cloud là où c'est utile ({names}).",
                why_en=(
                    "Without it, nobody is warned of a brute-force attack, malware or an unusual "
                    "download of your data. It is a paid service, billed per resource."
                ),
                why_fr=(
                    "Sans lui, personne n'est prévenu d'une attaque par force brute, d'un logiciel "
                    "malveillant ou d'un téléchargement anormal de vos données. C'est un service "
                    "payant, facturé par ressource."
                ),
                cli=" && ".join(
                    f"az security pricing create --name {plan} --tier Standard "
                    f"--subscription {q(subscription)}"
                    for plan in missing
                ),
                iac=iac(
                    "\n\n".join(
                        f'resource "azurerm_security_center_subscription_pricing" "{plan.lower()}" '
                        f'{{\n  tier          = "Standard"\n  resource_type = "{plan}"\n}}'
                        for plan in missing
                    ),
                    "targetScope = 'subscription'\n\n"
                    + "\n\n".join(
                        f"resource {plan[0].lower()}{plan[1:]} 'Microsoft.Security/pricings"
                        f"@2024-01-01' = {{\n  name: '{plan}'\n  properties: {{\n"
                        "    pricingTier: 'Standard'\n  }\n}"
                        for plan in missing
                    ),
                ),
                downtime_risk=DowntimeRisk.NONE,
                reversible=True,
                prerequisites=[
                    "Defender is billed per resource. Check the price of each plan first, and "
                    "start with production: "
                    "https://azure.microsoft.com/pricing/details/defender-for-cloud/",
                ],
                docs_url="https://learn.microsoft.com/azure/defender-for-cloud/enable-all-plans",
            ),
        )
