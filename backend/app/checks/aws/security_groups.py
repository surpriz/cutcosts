"""AWS-03 and AWS-04 - Security groups open to the whole Internet.

AWS-03, SSH (22) or RDP (3389) from 0.0.0.0/0 or ::/0. Default severity high:
these ports are scanned and brute-forced within minutes of being exposed,
and a weak or leaked key gives a shell on the machine.

AWS-04, a database port open to the Internet. Default severity critical:
a database answering on the Internet is one weak password away from a full
data leak, and databases are a ransomware target of choice.

Both lowered to low when the group is attached to no network interface:
nothing is reachable today, but the rule waits for the next resource that
uses the group. Security groups are free, so the cost is an explicit 0.
"""

import json
from dataclasses import dataclass
from typing import Any

from app.checks.aws.client import AWS_CONFIG, AwsCaller, require_regions
from app.checks.aws.common import AwsCheck, tags_dict
from app.checks.aws.helpers import q
from app.checks.aws.pricing import CostEstimate
from app.checks.engine.base import CheckContext, ControlSpec, FindingDraft, ResourceRef
from app.domain.enums import ActionType, DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

WORLD_IPV4 = "0.0.0.0/0"
WORLD_IPV6 = "::/0"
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
MAX_LISTED_INTERFACES = 20


@dataclass(frozen=True)
class OpenRule:
    """One ingress rule open to the world, as AWS stores it."""

    protocol: str
    from_port: int | None
    to_port: int | None
    cidr: str
    exposed_ports: tuple[int, ...]

    def as_permission(self) -> dict[str, Any]:
        """The exact ``IpPermissions`` item to revoke this rule."""
        permission: dict[str, Any] = {"IpProtocol": self.protocol}
        if self.protocol != "-1":
            permission["FromPort"] = self.from_port
            permission["ToPort"] = self.to_port
        if ":" in self.cidr:
            permission["Ipv6Ranges"] = [{"CidrIpv6": self.cidr}]
        else:
            permission["IpRanges"] = [{"CidrIp": self.cidr}]
        return permission


def open_rules(group: dict[str, Any], ports: dict[int, str]) -> list[OpenRule]:
    """Ingress rules of ``group`` letting the world reach one of ``ports`` over TCP."""
    found: list[OpenRule] = []
    for perm in group.get("IpPermissions", []):
        protocol = str(perm.get("IpProtocol", ""))
        if protocol not in ("-1", "tcp", "6"):
            continue
        from_port = perm.get("FromPort")
        to_port = perm.get("ToPort")
        if protocol == "-1" or from_port in (None, -1):
            exposed = tuple(sorted(ports))
        else:
            exposed = tuple(p for p in sorted(ports) if from_port <= p <= to_port)
        if not exposed:
            continue
        sources = [r.get("CidrIp") for r in perm.get("IpRanges", [])]
        sources += [r.get("CidrIpv6") for r in perm.get("Ipv6Ranges", [])]
        for cidr in sources:
            if cidr in (WORLD_IPV4, WORLD_IPV6):
                found.append(OpenRule(protocol, from_port, to_port, cidr, exposed))
    return found


async def interfaces_by_group(aws: AwsCaller, ec2: Any) -> dict[str, list[dict[str, Any]]]:
    """Network interfaces of the region, indexed by security group id."""
    by_group: dict[str, list[dict[str, Any]]] = {}
    async for eni in aws.paginate(ec2, "describe_network_interfaces", "NetworkInterfaces"):
        summary = {
            "id": eni.get("NetworkInterfaceId"),
            "type": eni.get("InterfaceType"),
            "description": eni.get("Description"),
            "public_ip": (eni.get("Association") or {}).get("PublicIp"),
            "instance_id": (eni.get("Attachment") or {}).get("InstanceId"),
        }
        for group in eni.get("Groups", []):
            by_group.setdefault(group["GroupId"], []).append(summary)
    return by_group


class _OpenSecurityGroupCheck(AwsCheck):
    """Shared logic; subclasses set ``spec``, ``ports`` and the wording."""

    ports: dict[int, str]
    downtime_risk: DowntimeRisk
    why_en: str
    why_fr: str
    prerequisites: list[str]
    per_region = True
    required_actions = ("ec2:DescribeSecurityGroups", "ec2:DescribeNetworkInterfaces")

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        regions = require_regions(self.spec.id, context.regions)
        session = self.session(context)
        aws = self.caller()
        drafts: list[FindingDraft] = []
        for region in regions:
            async with session.client("ec2", region_name=region, config=AWS_CONFIG) as ec2:
                groups = await aws.collect(ec2, "describe_security_groups", "SecurityGroups")
                flagged = [(g, open_rules(g, self.ports)) for g in groups]
                flagged = [(g, rules) for g, rules in flagged if rules]
                attached = await interfaces_by_group(aws, ec2) if flagged else {}
            for group, rules in flagged:
                drafts.append(self._draft(region, group, rules, attached.get(group["GroupId"], [])))
        return drafts

    def _draft(
        self,
        region: str,
        group: dict[str, Any],
        rules: list[OpenRule],
        interfaces: list[dict[str, Any]],
    ) -> FindingDraft:
        group_id = group["GroupId"]
        tags = tags_dict(group.get("Tags"))
        exposed = sorted({p for rule in rules for p in rule.exposed_ports})
        cost = CostEstimate.free("Security groups are not billed")
        return FindingDraft(
            resource=ResourceRef(
                resource_id=group_id,
                resource_type="security_group",
                region=region,
                name=tags.get("Name") or group.get("GroupName"),
                tags=tags or None,
            ),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            severity=None if interfaces else Severity.LOW,
            evidence={
                "group_id": group_id,
                "group_name": group.get("GroupName"),
                "vpc_id": group.get("VpcId"),
                "exposed_ports": {str(p): self.ports[p] for p in exposed},
                "open_rules": [
                    {
                        "protocol": r.protocol,
                        "from_port": r.from_port,
                        "to_port": r.to_port,
                        "source": r.cidr,
                    }
                    for r in rules
                ],
                "attached_interfaces": len(interfaces),
                "interfaces": interfaces[:MAX_LISTED_INTERFACES],
                "cost": cost.basis,
            },
            fix_guidance=self._guidance(group_id, region, rules, exposed),
        )

    def _guidance(
        self, group_id: str, region: str, rules: list[OpenRule], exposed: list[int]
    ) -> FixGuidance:
        permissions = json.dumps([r.as_permission() for r in rules], separators=(",", ":"))
        ports = ", ".join(f"{p} ({self.ports[p]})" for p in exposed)
        return FixGuidance(
            summary_en=f"Close {ports} to the Internet on security group {group_id} ({region}).",
            summary_fr=(
                f"Fermer {ports} à Internet sur le groupe de sécurité {group_id} ({region})."
            ),
            why_en=self.why_en,
            why_fr=self.why_fr,
            cli=(
                f"aws ec2 revoke-security-group-ingress --group-id {q(group_id)} "
                f"--region {q(region)} --ip-permissions {q(permissions)}"
            ),
            downtime_risk=self.downtime_risk,
            reversible=True,
            prerequisites=list(self.prerequisites),
            docs_url="https://docs.aws.amazon.com/vpc/latest/userguide/security-group-rules.html",
        )


class OpenRemoteAdmin(_OpenSecurityGroupCheck):
    spec = ControlSpec(
        id="AWS-03",
        provider="aws",
        title_en="SSH or RDP open to the Internet",
        title_fr="SSH ou RDP ouvert à Internet",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.PUBLIC_EXPOSURE,
        default_severity=Severity.HIGH,
    )
    ports = REMOTE_ADMIN_PORTS
    downtime_risk = DowntimeRisk.LOW
    why_en = (
        "SSH and RDP open to 0.0.0.0/0 are scanned and brute-forced within minutes. "
        "A weak password or a leaked key gives an attacker a shell on the machine."
    )
    why_fr = (
        "SSH et RDP ouverts à 0.0.0.0/0 sont scannés et attaqués par force brute en quelques "
        "minutes. Un mot de passe faible ou une clé fuitée donne un accès complet à la machine."
    )
    prerequisites = [
        "Set up another way in first: AWS Systems Manager Session Manager, a VPN, or a rule "
        "limited to your office IP range.",
    ]


class OpenDatabasePort(_OpenSecurityGroupCheck):
    spec = ControlSpec(
        id="AWS-04",
        provider="aws",
        title_en="Database port open to the Internet",
        title_fr="Port de base de données ouvert à Internet",
        action_type=ActionType.SECURE,
        finding_category=FindingCategory.PUBLIC_EXPOSURE,
        default_severity=Severity.CRITICAL,
    )
    ports = DATABASE_PORTS
    downtime_risk = DowntimeRisk.MEDIUM
    why_en = (
        "A database port reachable from the whole Internet is one weak password or one "
        "unpatched flaw away from a full data leak or a ransom."
    )
    why_fr = (
        "Un port de base de données joignable depuis tout Internet n'est qu'à un mot de passe "
        "faible ou une faille non corrigée d'une fuite de données complète ou d'une rançon."
    )
    prerequisites = [
        "List the clients that connect from outside the VPC and give them a narrower rule "
        "(their IP ranges, a VPN or a peering) before revoking this one.",
    ]
