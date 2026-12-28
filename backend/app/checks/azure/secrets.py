"""AZ-12 - Plain-text secret in the variables of a container.

Default severity high: anyone allowed to read the configuration (broad Reader
roles, CI, third-party tools) reads the secret.

Covers Container Apps, their jobs, and Container Instances. App Service and
Functions settings are NOT covered: reading them needs an operation that also
gives the keys, which the CutCosts role refuses on purpose.

Values are inspected in memory and dropped. A finding keeps only the variable
name and the label of the pattern that matched. Nothing here logs or caches.
"""

from collections.abc import Iterable, Iterator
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
from app.checks.azure.inventory import NOT_REGISTERED
from app.checks.engine.base import CheckContext, FindingDraft
from app.checks.secret_detection import detect_secret, safe_name
from app.domain.enums import DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance, IacSnippets
from app.domain.money import Money

CONTAINER_APP = "container_app"
CONTAINER_JOB = "container_app_job"
CONTAINER_GROUP = "container_instance"
# resource type -> (path, API version)
SOURCES = {
    CONTAINER_APP: ("Microsoft.App/containerApps", "2024-03-01"),
    CONTAINER_JOB: ("Microsoft.App/jobs", "2024-03-01"),
    CONTAINER_GROUP: ("Microsoft.ContainerInstance/containerGroups", "2023-05-01"),
}
_APPS_DOCS = "https://learn.microsoft.com/azure/container-apps/manage-secrets"
_ACI_DOCS = (
    "https://learn.microsoft.com/azure/container-instances/"
    "container-instances-environment-variables"
)


def _variables(resource_type: str, item: dict[str, Any]) -> Iterator[tuple[str, str]]:
    """(name, value) of the variables stored in clear. Secret ones have no value."""
    values = properties(item)
    if resource_type == CONTAINER_GROUP:
        containers = [
            {"env": properties(c).get("environmentVariables")}
            for c in [*(values.get("containers") or []), *(values.get("initContainers") or [])]
        ]
    else:
        template = values.get("template") or {}
        containers = [
            *(template.get("containers") or []),
            *(template.get("initContainers") or []),
        ]
    for container in containers:
        for variable in container.get("env") or []:
            if variable.get("value"):
                yield str(variable.get("name")), str(variable["value"])


def _matches(variables: Iterable[tuple[str, str]]) -> dict[str, str]:
    found = {}
    for name, value in variables:
        label = detect_secret(name, value)
        if label:
            found[name] = label
    return dict(sorted(found.items()))


class ContainerPlaintextSecret(AzureCheck):
    spec = security_spec(
        "AZ-12",
        "Plain-text secret in container variables",
        "Secret en clair dans les variables d'un conteneur",
        FindingCategory.SECRET_LEAK,
        Severity.HIGH,
    )
    required_actions = tuple(f"{path}/read" for path, _version in SOURCES.values())

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        azure = self.caller(context)
        drafts = []
        for resource_type, (path, version) in SOURCES.items():
            items = await azure.list_all(
                f"{azure.session.scope}/providers/{path}", version, absent=NOT_REGISTERED
            )
            for item in items or []:
                if not azure.session.in_scope(str(item["id"])):
                    continue
                found = _matches(_variables(resource_type, item))
                if found:
                    drafts.append(await self._draft(context, resource_type, item, found))
        return drafts

    async def _draft(
        self,
        context: CheckContext,
        resource_type: str,
        item: dict[str, Any],
        found: dict[str, str],
    ) -> FindingDraft:
        name, names = str(item["name"]), ", ".join(found)
        cost = await self.billed(context, item["id"])
        return FindingDraft(
            resource=resource_ref(item, resource_type),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={
                "variables": [{"name": n, "pattern": label} for n, label in found.items()],
                "cost": cost.basis,
            },
            fix_guidance=FixGuidance(
                summary_en=f"Store {names} of {name} as a secret, then renew the exposed values.",
                summary_fr=(
                    f"Stocker {names} de {name} comme secret, puis renouveler les valeurs exposées."
                ),
                why_en=(
                    "These variables are shown in clear to anyone who can read the configuration: "
                    "colleagues, CI tools, suppliers. A leaked key turns into a bill or a data "
                    "leak within hours."
                ),
                why_fr=(
                    "Ces variables sont affichées en clair à quiconque lit la configuration : "
                    "collègues, outils de CI, prestataires. Une clé fuitée devient une facture ou "
                    "une fuite de données en quelques heures."
                ),
                cli=self._command(context, resource_type, item, list(found)),
                iac=self._snippets(resource_type, next(iter(found))),
                downtime_risk=DowntimeRisk.MEDIUM,
                reversible=True,
                prerequisites=[
                    "Renew each value at its source (database, API provider): the old one must be "
                    "considered known.",
                    self._next_step(resource_type, item, names),
                ],
                docs_url=_ACI_DOCS if resource_type == CONTAINER_GROUP else _APPS_DOCS,
            ),
        )

    @staticmethod
    def _next_step(resource_type: str, item: dict[str, Any], names: str) -> str:
        if resource_type != CONTAINER_GROUP:
            return "Replace <new-value> yourself. Do not paste a secret in a shared terminal."
        # Variables cannot be changed on a running group: it is created again.
        return (
            f"In container.yaml, replace value by secureValue for {names}, then create the group "
            f"again: az container create --resource-group {q(resource_group(item['id']))} "
            "--file container.yaml. Delete the file afterwards."
        )

    @staticmethod
    def _command(
        context: CheckContext, resource_type: str, item: dict[str, Any], names: list[str]
    ) -> str:
        where = (
            f"--name {q(str(item['name']))} --resource-group {q(resource_group(item['id']))} "
            f"--subscription {q(context.account_identifier)}"
        )
        if resource_type == CONTAINER_GROUP:
            return f"az container export {where} --file container.yaml"
        group = "az containerapp job" if resource_type == CONTAINER_JOB else "az containerapp"
        secrets = {n: safe_name(n).lower().replace("_", "-").strip("-.") for n in names}
        stored = " ".join(q(f"{secret}=<new-value>") for secret in secrets.values())
        used = " ".join(q(f"{n}=secretref:{secret}") for n, secret in secrets.items())
        return (
            f"{group} secret set {where} --secrets {stored} && "
            f"{group} update {where} --set-env-vars {used}"
        )

    @staticmethod
    def _snippets(resource_type: str, name: str) -> IacSnippets:
        shown = one_line(name)
        secret = safe_name(name).lower().replace("_", "-")
        if resource_type == CONTAINER_GROUP:
            return iac(
                "# In the container block of azurerm_container_group\n"
                f'secure_environment_variables = {{\n  "{shown}" = var.secret_value\n}}',
                "// In the container\nenvironmentVariables: [\n"
                f"  {{ name: '{shown}', secureValue: secretValue }} // @secure() param\n]",
            )
        return iac(
            f'secret {{\n  name  = "{secret}"\n  value = var.secret_value\n}}\n'
            f'# In the container block\nenv {{\n  name        = "{shown}"\n'
            f'  secret_name = "{secret}"\n}}',
            "// In configuration\nsecrets: [\n"
            f"  {{ name: '{secret}', value: secretValue }} // @secure() param\n]\n"
            f"// In the container\nenv: [\n  {{ name: '{shown}', secretRef: '{secret}' }}\n]",
        )
