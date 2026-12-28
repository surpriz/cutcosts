"""Privileged access to the subscription: AZ-06 and AZ-07.

AZ-06, more than three owners. Default severity high: each owner can read,
change and delete everything, and give those rights to others. One stolen
password among them is enough. Microsoft recommends three at most.

AZ-07, an application that owns the subscription. Default severity high: an
application signs in with a secret or a certificate, without MFA, often from a
CI tool. Whoever steals it owns the subscription.

These two stand where AWS checks MFA: the MFA state of the users lives in the
Entra directory, which the CutCosts role cannot read (and does not ask for).

Roles inherited from a management group count too: they apply just the same.
"""

from typing import Any

from app.checks.azure.common import AzureCheck, iac, properties, q, security_spec
from app.checks.azure.pricing import not_billed
from app.checks.engine.base import CheckContext, FindingDraft, ResourceRef, account_resource
from app.domain.enums import DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

OWNER = "8e3af657-a8ff-443c-a75c-2fe8c4bcb635"
# Can give itself any role: as powerful as Owner, unless a condition limits it.
USER_ACCESS_ADMINISTRATOR = "18d7d88d-d35e-4fb5-a5c3-7773c20a72d9"
ROLE_NAMES = {OWNER: "Owner", USER_ACCESS_ADMINISTRATOR: "User Access Administrator"}
MAX_OWNERS = 3
PEOPLE = frozenset({"User", "Group", "ForeignGroup"})
_DOCS = "https://learn.microsoft.com/azure/role-based-access-control/best-practices"


class _PrivilegedAccessCheck(AzureCheck):
    required_actions = ("Microsoft.Authorization/roleAssignments/read",)

    async def _assignments(self, context: CheckContext) -> list[dict[str, Any]]:
        """Roles given on the whole subscription, inherited ones included."""
        azure = self.caller(context)
        items = await azure.require_list(
            f"{azure.session.scope}/providers/Microsoft.Authorization/roleAssignments",
            "2022-04-01",
            **{"$filter": "atScope()"},
        )
        return [{"id": str(item["id"]), **properties(item)} for item in items]


def _role(assignment: dict[str, Any]) -> str:
    return str(assignment.get("roleDefinitionId", "")).rsplit("/", 1)[-1].lower()


class TooManyOwners(_PrivilegedAccessCheck):
    spec = security_spec(
        "AZ-06",
        "More than three owners on the subscription",
        "Plus de trois propriétaires sur l'abonnement",
        FindingCategory.IAM_HYGIENE,
        Severity.HIGH,
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        owners = {
            str(a["principalId"]): str(a["principalType"])
            for a in await self._assignments(context)
            if _role(a) == OWNER and a.get("principalType") in PEOPLE
        }
        if len(owners) <= MAX_OWNERS:
            return []
        groups = sum(1 for kind in owners.values() if kind != "User")
        scope = f"/subscriptions/{context.account_identifier}"
        cost = not_billed(context.billing_currency, "Roles are not billed")
        return [
            FindingDraft(
                resource=account_resource(context),
                monthly_cost=cost.money,
                monthly_saving=Money.zero(cost.money.currency),
                evidence={
                    "owner_count": len(owners),
                    "groups": groups,
                    "note": "A group counts once: its members are not visible to CutCosts.",
                    "owners": [{"object_id": k, "type": v} for k, v in sorted(owners.items())],
                    "cost": cost.basis,
                },
                fix_guidance=FixGuidance(
                    summary_en=f"Reduce the owners of the subscription from {len(owners)} to 3.",
                    summary_fr=(
                        f"Ramener le nombre de propriétaires de l'abonnement de {len(owners)} à 3."
                    ),
                    why_en=(
                        "Each owner can read, change and delete everything. The more there are, "
                        "the more likely one stolen account takes the whole subscription down."
                    ),
                    why_fr=(
                        "Chaque propriétaire peut tout lire, tout modifier et tout supprimer. "
                        "Plus ils sont nombreux, plus il est probable qu'un compte volé "
                        "compromette tout l'abonnement."
                    ),
                    cli=(
                        f"az role assignment list --role Owner --scope {q(scope)} "
                        "--include-inherited --output table"
                    ),
                    iac=iac(
                        "# In the azurerm_role_assignment of those who only deploy\n"
                        'role_definition_name = "Contributor"',
                        "// In the role assignment of those who only deploy (Contributor)\n"
                        "roleDefinitionId: subscriptionResourceId("
                        "'Microsoft.Authorization/roleDefinitions', "
                        "'b24988ac-6180-42a0-ab88-20f7382dd24c')",
                    ),
                    downtime_risk=DowntimeRisk.LOW,
                    reversible=True,
                    prerequisites=[
                        "Keep at least two owners, or you can lock yourself out.",
                        "The command only lists the owners. For each one to remove, give the role "
                        "really needed (Contributor, Reader), then run: az role assignment delete "
                        "--ids <id from the list>",
                    ],
                    docs_url=_DOCS,
                ),
            )
        ]


class ApplicationOwner(_PrivilegedAccessCheck):
    spec = security_spec(
        "AZ-07",
        "Application with full control of the subscription",
        "Application avec le contrôle total de l'abonnement",
        FindingCategory.IAM_HYGIENE,
        Severity.HIGH,
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        return [
            self._draft(context, assignment)
            for assignment in await self._assignments(context)
            if assignment.get("principalType") == "ServicePrincipal"
            and (
                _role(assignment) == OWNER
                or (
                    _role(assignment) == USER_ACCESS_ADMINISTRATOR
                    and not assignment.get("condition")
                )
            )
        ]

    def _draft(self, context: CheckContext, assignment: dict[str, Any]) -> FindingDraft:
        principal, role = str(assignment["principalId"]), ROLE_NAMES[_role(assignment)]
        cost = not_billed(context.billing_currency, "Roles are not billed")
        return FindingDraft(
            resource=ResourceRef(
                resource_id=assignment["id"].lower(),
                resource_type="role_assignment",
                name=f"{role} - {principal}",
            ),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={
                "role": role,
                "application_object_id": principal,
                "scope": assignment.get("scope"),
                "cost": cost.basis,
            },
            fix_guidance=FixGuidance(
                summary_en=f"Take the {role} role away from application {principal}.",
                summary_fr=f"Retirer le rôle {role} à l'application {principal}.",
                why_en=(
                    "An application signs in without MFA. Whoever steals its secret, for example "
                    "from a CI tool, controls the whole subscription."
                ),
                why_fr=(
                    "Une application se connecte sans MFA. Quiconque vole son secret, par exemple "
                    "dans un outil de CI, contrôle tout l'abonnement."
                ),
                cli=f"az role assignment delete --ids {q(assignment['id'])}",
                iac=iac(
                    "# In the azurerm_role_assignment of the application\n"
                    'role_definition_name = "Contributor"\n'
                    "scope                = azurerm_resource_group.app.id # only what it deploys",
                    "// Role assignment of the application, in the resource group it deploys\n"
                    "roleDefinitionId: subscriptionResourceId("
                    "'Microsoft.Authorization/roleDefinitions', "
                    "'b24988ac-6180-42a0-ab88-20f7382dd24c')",
                ),
                downtime_risk=DowntimeRisk.HIGH,
                reversible=True,
                prerequisites=[
                    f"Find the application: az ad sp show --id {q(principal)}",
                    "Give it a narrower role first (Contributor on its resource group), otherwise "
                    "the deployments that rely on it stop.",
                ],
                docs_url=_DOCS,
            ),
        )
