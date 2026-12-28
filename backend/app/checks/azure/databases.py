"""Managed databases: AZ-05 (open firewall) and AZ-11 (missing encryption).

AZ-05, default severity high: the database sign-in page answers the whole
Internet. One notch below AZ-04: Azure keeps the service itself patched.

AZ-11, default severity medium: data readable on the wire or in a stolen copy,
but only by someone already well placed. It covers what can really be turned
off on Azure: SQL encryption at rest (TDE), and encrypted connections on
storage accounts, PostgreSQL and MySQL. Managed disks are always encrypted by
Azure, so checking them would never find anything.
"""

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.checks.azure.common import (
    AzureCheck,
    iac,
    last_segment,
    properties,
    q,
    resource_group,
    resource_ref,
    security_spec,
)
from app.checks.azure.storage import STORAGE_ACCOUNT
from app.checks.engine.base import CheckContext, CheckFailedError, FindingDraft
from app.domain.enums import DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance, IacSnippets
from app.domain.money import Money

# Half of all IPv4 addresses. Two rules of one half each add up.
WHOLE_INTERNET = 2**31


@dataclass(frozen=True)
class Engine:
    kind: str  # inventory kind
    resource_type: str
    label: str
    api_version: str
    cli: str  # az command group
    provider: str


SQL = Engine("sql_servers", "sql_server", "Azure SQL", "2021-11-01", "sql server", "Microsoft.Sql")
POSTGRESQL = Engine(
    "postgresql_servers",
    "postgresql_server",
    "PostgreSQL",
    "2024-08-01",
    "postgres flexible-server",
    "Microsoft.DBforPostgreSQL",
)
MYSQL = Engine(
    "mysql_servers",
    "mysql_server",
    "MySQL",
    "2023-12-30",
    "mysql flexible-server",
    "Microsoft.DBforMySQL",
)
ENGINES = (SQL, POSTGRESQL, MYSQL)


def _size(rule: dict[str, Any]) -> int:
    values = properties(rule)
    try:
        first = int(ipaddress.IPv4Address(values.get("startIpAddress")))
        last = int(ipaddress.IPv4Address(values.get("endIpAddress")))
    except ValueError:
        return 0
    return max(last - first + 1, 0)


def _public(engine: Engine, server: dict[str, Any]) -> bool:
    values = properties(server)
    if engine is not SQL:
        values = values.get("network") or {}
    return str(values.get("publicNetworkAccess", "Enabled")) == "Enabled"


class OpenDatabaseServer(AzureCheck):
    spec = security_spec(
        "AZ-05",
        "Database server open to the whole Internet",
        "Serveur de base de données ouvert à tout Internet",
        FindingCategory.PUBLIC_EXPOSURE,
        Severity.HIGH,
    )
    required_actions = tuple(
        f"{engine.provider}/{path}/read"
        for engine in ENGINES
        for path in (
            ("servers", "servers/firewallRules")
            if engine is SQL
            else ("flexibleServers", "flexibleServers/firewallRules")
        )
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        azure, inventory = self.caller(context), self.inventory(context)
        drafts = []
        for engine in ENGINES:
            for server in await inventory.resources(azure, engine.kind):
                if not _public(engine, server):
                    continue
                rules = await azure.require_list(
                    f"{server['id']}/firewallRules", engine.api_version
                )
                wide = [rule for rule in rules if _size(rule) >= WHOLE_INTERNET // 256]
                if sum(_size(rule) for rule in wide) >= WHOLE_INTERNET:
                    drafts.append(await self._draft(context, engine, server, wide))
        return drafts

    async def _draft(
        self,
        context: CheckContext,
        engine: Engine,
        server: dict[str, Any],
        rules: list[dict[str, Any]],
    ) -> FindingDraft:
        name, group = str(server["name"]), resource_group(server["id"])
        names = sorted(str(rule.get("name") or last_segment(rule["id"])) for rule in rules)
        # The server and the rule are named differently in "az sql" and the others.
        flags = "--server {s} --name {r}" if engine is SQL else "--name {s} --rule-name {r}"
        cost = await self.billed(context, server["id"])
        return FindingDraft(
            resource=resource_ref(server, engine.resource_type),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={
                "engine": engine.label,
                "firewall_rules": [
                    {
                        "name": str(rule.get("name")),
                        "start": properties(rule).get("startIpAddress"),
                        "end": properties(rule).get("endIpAddress"),
                    }
                    for rule in rules
                ],
                "cost": cost.basis,
            },
            fix_guidance=FixGuidance(
                summary_en=f"Remove the firewall rule open to the Internet on {name}.",
                summary_fr=f"Supprimer la règle de pare-feu ouverte à Internet sur {name}.",
                why_en=(
                    f"Any computer in the world can try passwords on this {engine.label} server. "
                    "One weak or leaked password is enough to copy or erase the data."
                ),
                why_fr=(
                    f"N'importe quel ordinateur au monde peut essayer des mots de passe sur ce "
                    f"serveur {engine.label}. Un seul mot de passe faible ou fuité suffit pour "
                    "copier ou effacer les données."
                ),
                cli=" && ".join(
                    f"az {engine.cli} firewall-rule delete --resource-group {q(group)} "
                    f"--subscription {q(context.account_identifier)} "
                    + flags.format(s=q(name), r=q(rule))
                    + ("" if engine is SQL else " --yes")
                    for rule in names
                ),
                iac=iac(
                    "# In the firewall rule resource of the server\n"
                    'start_ip_address = "203.0.113.10" # your own range\n'
                    'end_ip_address   = "203.0.113.20"',
                    f"// In {engine.provider}/.../firewallRules\nproperties: {{\n"
                    "  startIpAddress: '203.0.113.10' // your own range\n"
                    "  endIpAddress: '203.0.113.20'\n}",
                ),
                downtime_risk=DowntimeRisk.MEDIUM,
                reversible=True,
                prerequisites=[
                    "List who connects from outside and add a rule for their addresses first, or "
                    "use a private endpoint."
                ],
                docs_url="https://learn.microsoft.com/azure/azure-sql/database/firewall-configure",
            ),
        )


@dataclass(frozen=True)
class _Gap:
    item: dict[str, Any]
    resource_type: str
    billed_id: str
    setting: str
    summary_en: str
    summary_fr: str
    why_en: str
    why_fr: str
    cli: str
    iac: IacSnippets
    downtime_risk: DowntimeRisk
    prerequisite: str
    docs_url: str


_WIRE_EN = (
    "Passwords and data can travel in clear. Someone on the path (shared Wi-Fi, a compromised "
    "network) reads them."
)
_WIRE_FR = (
    "Mots de passe et données peuvent circuler en clair. Quelqu'un placé sur le chemin (Wi-Fi "
    "partagé, réseau compromis) peut les lire."
)
_WIRE_FIRST = "Check that every client connects with TLS: the others are refused at once."


class MissingEncryption(AzureCheck):
    spec = security_spec(
        "AZ-11",
        "Database or storage without encryption",
        "Base de données ou stockage sans chiffrement",
        FindingCategory.ENCRYPTION,
        Severity.MEDIUM,
    )
    required_actions = (
        "Microsoft.Storage/storageAccounts/read",
        "Microsoft.Sql/servers/read",
        "Microsoft.Sql/servers/databases/read",
        "Microsoft.Sql/servers/databases/transparentDataEncryption/read",
        "Microsoft.DBforPostgreSQL/flexibleServers/read",
        "Microsoft.DBforPostgreSQL/flexibleServers/configurations/read",
        "Microsoft.DBforMySQL/flexibleServers/read",
        "Microsoft.DBforMySQL/flexibleServers/configurations/read",
    )

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        drafts: list[FindingDraft] = []
        failures: list[CheckFailedError] = []
        # One refused service must not hide what the others already show.
        for source in (self._storage, self._sql, self._servers):
            try:
                drafts += [await self._draft(context, gap) for gap in await source(context)]
            except CheckFailedError as exc:
                failures.append(exc)
        if failures:
            first = failures[0]
            raise CheckFailedError(self.spec.id, first.code, first.detail, partial=drafts)
        return drafts

    async def _storage(self, context: CheckContext) -> Iterable[_Gap]:
        accounts = await self.inventory(context).resources(self.caller(context), "storage_accounts")
        return [
            _Gap(
                item=account,
                resource_type=STORAGE_ACCOUNT,
                billed_id=account["id"],
                setting="supportsHttpsTrafficOnly",
                summary_en=f"Refuse unencrypted connections on storage account {account['name']}.",
                summary_fr=(
                    f"Refuser les connexions non chiffrées sur le compte de stockage "
                    f"{account['name']}."
                ),
                why_en=_WIRE_EN,
                why_fr=_WIRE_FR,
                cli=(
                    f"az storage account update --name {q(str(account['name']))} "
                    f"--resource-group {q(resource_group(account['id']))} "
                    f"--subscription {q(context.account_identifier)} --https-only true"
                ),
                iac=iac(
                    "# In azurerm_storage_account\nhttps_traffic_only_enabled = true",
                    "// In Microsoft.Storage/storageAccounts\n"
                    "properties: {\n  supportsHttpsTrafficOnly: true\n}",
                ),
                downtime_risk=DowntimeRisk.LOW,
                prerequisite="NFS shares need this setting off: check that the account has none.",
                docs_url="https://learn.microsoft.com/azure/storage/common/storage-require-secure-transfer",
            )
            for account in accounts
            if properties(account).get("supportsHttpsTrafficOnly") is False
        ]

    async def _sql(self, context: CheckContext) -> Iterable[_Gap]:
        azure = self.caller(context)
        gaps = []
        for server in await self.inventory(context).resources(azure, "sql_servers"):
            databases = await azure.require_list(f"{server['id']}/databases", SQL.api_version)
            for database in databases:
                if str(database.get("name")).lower() == "master":
                    continue  # managed by Azure, cannot be encrypted by the customer
                settings = await azure.require_list(
                    f"{database['id']}/transparentDataEncryption", SQL.api_version
                )
                if not any(properties(s).get("state") == "Disabled" for s in settings):
                    continue
                gaps.append(self._tde_gap(context, server, database))
        return gaps

    @staticmethod
    def _tde_gap(context: CheckContext, server: dict[str, Any], database: dict[str, Any]) -> _Gap:
        return _Gap(
            item=database,
            resource_type="sql_database",
            billed_id=database["id"],
            setting="transparentDataEncryption",
            summary_en=f"Turn on encryption at rest for SQL database {database['name']}.",
            summary_fr=f"Activer le chiffrement au repos de la base SQL {database['name']}.",
            why_en=(
                "The database files and their backups are stored in clear. Azure encrypts them "
                "by default: someone turned it off. Encryption is free."
            ),
            why_fr=(
                "Les fichiers de la base et ses sauvegardes sont stockés en clair. Azure les "
                "chiffre par défaut : quelqu'un a coupé cette protection. Elle est gratuite."
            ),
            cli=(
                f"az sql db tde set --database {q(str(database['name']))} "
                f"--server {q(str(server['name']))} "
                f"--resource-group {q(resource_group(server['id']))} "
                f"--subscription {q(context.account_identifier)} --status Enabled"
            ),
            iac=iac(
                "# In azurerm_mssql_database\ntransparent_data_encryption_enabled = true",
                "resource tde 'Microsoft.Sql/servers/databases/transparentDataEncryption"
                "@2021-11-01' = {\n  parent: database // your database resource\n"
                "  name: 'current'\n  properties: {\n    state: 'Enabled'\n  }\n}",
            ),
            downtime_risk=DowntimeRisk.NONE,
            prerequisite=(
                "Run it outside peak hours: encrypting a large database uses some of its capacity."
            ),
            docs_url="https://learn.microsoft.com/azure/azure-sql/database/transparent-data-encryption-tde-overview",
        )

    async def _servers(self, context: CheckContext) -> Iterable[_Gap]:
        azure = self.caller(context)
        gaps = []
        for engine in (POSTGRESQL, MYSQL):
            for server in await self.inventory(context).resources(azure, engine.kind):
                setting = await azure.get(
                    f"{server['id']}/configurations/require_secure_transport",
                    engine.api_version,
                )
                if str(properties(setting or {}).get("value")).upper() == "OFF":
                    gaps.append(self._transport_gap(context, engine, server))
        return gaps

    @staticmethod
    def _transport_gap(context: CheckContext, engine: Engine, server: dict[str, Any]) -> _Gap:
        block = "postgresql" if engine is POSTGRESQL else "mysql"
        return _Gap(
            item=server,
            resource_type=engine.resource_type,
            billed_id=server["id"],
            setting="require_secure_transport",
            summary_en=f"Refuse unencrypted connections on {engine.label} server {server['name']}.",
            summary_fr=(
                f"Refuser les connexions non chiffrées sur le serveur {engine.label} "
                f"{server['name']}."
            ),
            why_en=_WIRE_EN,
            why_fr=_WIRE_FR,
            cli=(
                f"az {engine.cli} parameter set --server-name {q(str(server['name']))} "
                f"--resource-group {q(resource_group(server['id']))} "
                f"--subscription {q(context.account_identifier)} "
                "--name require_secure_transport --value on"
            ),
            iac=iac(
                f"# In an azurerm_{block}_flexible_server_configuration\n"
                'name  = "require_secure_transport"\nvalue = "ON"',
                f"resource tls '{engine.provider}/flexibleServers/configurations"
                f"@{engine.api_version}' = {{\n  parent: server // your server resource\n"
                "  name: 'require_secure_transport'\n  properties: {\n    value: 'ON'\n"
                "    source: 'user-override'\n  }\n}",
            ),
            downtime_risk=DowntimeRisk.MEDIUM,
            prerequisite=_WIRE_FIRST,
            docs_url=(
                "https://learn.microsoft.com/azure/postgresql/flexible-server/"
                "how-to-connect-tls-ssl"
                if engine is POSTGRESQL
                else "https://learn.microsoft.com/azure/mysql/flexible-server/"
                "how-to-connect-tls-ssl"
            ),
        )

    async def _draft(self, context: CheckContext, gap: _Gap) -> FindingDraft:
        cost = await self.billed(context, gap.billed_id)
        return FindingDraft(
            resource=resource_ref(gap.item, gap.resource_type),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={"setting_off": gap.setting, "cost": cost.basis},
            fix_guidance=FixGuidance(
                summary_en=gap.summary_en,
                summary_fr=gap.summary_fr,
                why_en=gap.why_en,
                why_fr=gap.why_fr,
                cli=gap.cli,
                iac=gap.iac,
                downtime_risk=gap.downtime_risk,
                reversible=True,
                prerequisites=[gap.prerequisite],
                docs_url=gap.docs_url,
            ),
        )
