"""AZ-03 and AZ-04 - Network security groups open to the whole Internet.

AZ-03, SSH (22) or RDP (3389). Default severity high: these ports are scanned
and brute-forced within minutes of being exposed.

AZ-04, a database port. Default severity critical: a database answering on the
Internet is one weak password away from a full data leak.

Both lowered to low when the group protects no subnet and no network card.

Rules are read the way Azure applies them: by priority, first match wins, so an
earlier "deny" closes the port. Limit: a machine can sit behind two groups (its
subnet's and its own). Each group is judged alone, and the evidence says so.
"""

from dataclasses import dataclass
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
from app.checks.azure.pricing import not_billed
from app.checks.engine.base import CheckContext, FindingDraft
from app.domain.enums import DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

INTERNET = frozenset({"*", "0.0.0.0/0", "::/0", "internet", "any", "0.0.0.0", "/0"})
ANYWHERE = frozenset({"*", "0.0.0.0/0", "::/0", "any"})
REMOTE_ADMIN_PORTS = {22: "SSH", 3389: "RDP"}
DATABASE_PORTS = {
    1433: "SQL Server",
    1521: "Oracle",
    3306: "MySQL/MariaDB",
    5432: "PostgreSQL",
    5984: "CouchDB",
    6379: "Redis",
    7000: "Cassandra (inter-node)",
    9042: "Cassandra",
    9200: "Elasticsearch/OpenSearch",
    11211: "Memcached",
    27017: "MongoDB",
    27018: "MongoDB",
}
MAX_LISTED = 20


def _values(rule: dict[str, Any], single: str, several: str) -> set[str]:
    found = [rule.get(single), *(rule.get(several) or [])]
    return {str(value).lower() for value in found if value}


def _covers_port(rule: dict[str, Any], port: int) -> bool:
    for value in _values(rule, "destinationPortRange", "destinationPortRanges"):
        if value == "*":
            return True
        first, _, last = value.partition("-")
        if first.isdigit() and int(first) <= port <= int(last if last.isdigit() else first):
            return True
    return False


def opening_rule(rules: list[dict[str, Any]], port: int) -> dict[str, Any] | None:
    """The rule letting the whole Internet reach ``port`` over TCP, if any."""
    inbound = [r for r in rules if str(properties(r).get("direction")).lower() == "inbound"]
    for rule in sorted(inbound, key=lambda r: int(properties(r).get("priority") or 65500)):
        values = properties(rule)
        if str(values.get("protocol")).lower() not in ("tcp", "*"):
            continue
        if not _covers_port(values, port):
            continue
        if not _values(values, "sourceAddressPrefix", "sourceAddressPrefixes") & INTERNET:
            continue
        if str(values.get("access")).lower() == "allow":
            return rule
        # A deny limited to one address leaves the port open on the others.
        targets = _values(values, "destinationAddressPrefix", "destinationAddressPrefixes")
        if targets & ANYWHERE or "virtualnetwork" in targets:
            return None
    return None


@dataclass(frozen=True)
class _Wording:
    why_en: str
    why_fr: str
    prerequisite: str
    downtime_risk: DowntimeRisk


class _OpenGroupCheck(AzureCheck):
    """Shared logic; subclasses set ``spec``, ``ports`` and the wording."""

    ports: dict[int, str]
    wording: _Wording
    required_actions = ("Microsoft.Network/networkSecurityGroups/read",)

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        drafts = []
        groups = await self.inventory(context).resources(
            self.caller(context), "network_security_groups"
        )
        for group in groups:
            rules = properties(group).get("securityRules") or []
            opened = {port: opening_rule(rules, port) for port in sorted(self.ports)}
            exposed = {port: rule for port, rule in opened.items() if rule}
            if exposed:
                drafts.append(self._draft(context, group, exposed))
        return drafts

    def _draft(
        self, context: CheckContext, group: dict[str, Any], exposed: dict[int, dict[str, Any]]
    ) -> FindingDraft:
        name, rg = str(group["name"]), resource_group(group["id"])
        cards = [str(i["id"]) for i in properties(group).get("networkInterfaces") or []]
        subnets = [str(i["id"]) for i in properties(group).get("subnets") or []]
        rules = {str(rule["name"]): properties(rule) for rule in exposed.values()}
        ports = ", ".join(f"{port} ({self.ports[port]})" for port in exposed)
        names = ", ".join(sorted(rules))
        cost = not_billed(context.billing_currency, "Network security groups are not billed")
        return FindingDraft(
            resource=resource_ref(group, "network_security_group"),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            severity=None if cards or subnets else Severity.LOW,
            evidence={
                "exposed_ports": {str(port): self.ports[port] for port in exposed},
                "open_rules": [
                    {
                        "name": rule_name,
                        "priority": rule.get("priority"),
                        "protocol": rule.get("protocol"),
                        "source": sorted(
                            _values(rule, "sourceAddressPrefix", "sourceAddressPrefixes")
                        ),
                        "ports": sorted(
                            _values(rule, "destinationPortRange", "destinationPortRanges")
                        ),
                    }
                    for rule_name, rule in sorted(rules.items())
                ],
                "network_interfaces": cards[:MAX_LISTED],
                "subnets": subnets[:MAX_LISTED],
                "note": "Another group on the subnet or the machine may still block the port.",
                "cost": cost.basis,
            },
            fix_guidance=FixGuidance(
                summary_en=f"Close {ports} to the Internet on {name} (rule {names}).",
                summary_fr=f"Fermer {ports} à Internet sur {name} (règle {names}).",
                why_en=self.wording.why_en,
                why_fr=self.wording.why_fr,
                cli=" && ".join(
                    f"az network nsg rule delete --nsg-name {q(name)} --resource-group {q(rg)} "
                    f"--subscription {q(context.account_identifier)} --name {q(rule_name)}"
                    for rule_name in sorted(rules)
                ),
                iac=iac(
                    f"# In the azurerm_network_security_rule {one_line(names)}\n"
                    'source_address_prefix = "203.0.113.0/24" # your own range',
                    f"// In the security rule {one_line(names)}\n"
                    "sourceAddressPrefix: '203.0.113.0/24' // your own range",
                ),
                downtime_risk=self.wording.downtime_risk,
                reversible=True,
                prerequisites=[
                    self.wording.prerequisite,
                    "The rule may also open other ports: read its details in the evidence, and "
                    "narrow its source instead of deleting it if something else relies on it.",
                ],
                docs_url="https://learn.microsoft.com/azure/virtual-network/manage-network-security-group",
            ),
        )


class OpenRemoteAdmin(_OpenGroupCheck):
    spec = security_spec(
        "AZ-03",
        "SSH or RDP open to the Internet",
        "SSH ou RDP ouvert à Internet",
        FindingCategory.PUBLIC_EXPOSURE,
        Severity.HIGH,
    )
    ports = REMOTE_ADMIN_PORTS
    wording = _Wording(
        "SSH and RDP open to the Internet are scanned and brute-forced within minutes. "
        "A weak password or a leaked key gives an attacker control of the machine.",
        "SSH et RDP ouverts à Internet sont scannés et attaqués par force brute en quelques "
        "minutes. Un mot de passe faible ou une clé fuitée donne le contrôle de la machine.",
        "Set up another way in first: Azure Bastion, a VPN, or a rule limited to your office "
        "IP range.",
        DowntimeRisk.LOW,
    )


class OpenDatabasePort(_OpenGroupCheck):
    spec = security_spec(
        "AZ-04",
        "Database port open to the Internet",
        "Port de base de données ouvert à Internet",
        FindingCategory.PUBLIC_EXPOSURE,
        Severity.CRITICAL,
    )
    ports = DATABASE_PORTS
    wording = _Wording(
        "A database port reachable from the whole Internet is one weak password or one "
        "unpatched flaw away from a full data leak or a ransom.",
        "Un port de base de données joignable depuis tout Internet n'est qu'à un mot de passe "
        "faible ou une faille non corrigée d'une fuite complète ou d'une rançon.",
        "List the clients that connect from outside the network and give them a narrower rule "
        "(their IP ranges, a VPN or a peering) before deleting this one.",
        DowntimeRisk.MEDIUM,
    )
