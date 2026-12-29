"""AZ-13 - DNS record pointing to an Azure resource that no longer exists.

Default severity high: whoever creates a resource with the freed name serves
content under your domain: phishing, cookie theft, malware with your name on it.

Only CNAME records of public zones, towards Azure names that anyone can claim,
and only when the name is confirmed unknown to the DNS. Names still held by a
public IP or a container group of the subscription are left alone: a stopped
resource may not answer while still owning its name.

Passive: one DNS lookup per record. Nothing is created or claimed.
"""

import asyncio
import socket
from collections.abc import Awaitable, Callable
from typing import Any

from app.checks.azure.common import (
    AzureCheck,
    iac,
    one_line,
    properties,
    q,
    resource_group,
    security_spec,
)
from app.checks.azure.inventory import NOT_REGISTERED
from app.checks.azure.pricing import not_billed
from app.checks.engine.base import CheckContext, CheckFailedError, FindingDraft, ResourceRef
from app.domain.enums import DowntimeRisk, FindingCategory, Severity
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

CLAIMABLE_SUFFIXES = (
    ".azurewebsites.net",
    ".cloudapp.azure.com",
    ".cloudapp.net",
    ".trafficmanager.net",
    ".blob.core.windows.net",
    ".web.core.windows.net",
    ".azureedge.net",
    ".azurefd.net",
    ".azurecontainer.io",
    ".azure-api.net",
)

Exists = Callable[[str], Awaitable[bool]]


async def name_exists(hostname: str) -> bool:
    """False only when the DNS says the name is unknown.

    Any other failure (resolver down, timeout) is raised: it proves nothing.
    """
    try:
        await asyncio.get_running_loop().getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        if exc.errno == socket.EAI_NONAME:
            return False
        if exc.errno == getattr(socket, "EAI_NODATA", None):
            return True  # the name is held, it only has no address for now
        raise
    return True


class DanglingDnsRecord(AzureCheck):
    spec = security_spec(
        "AZ-13",
        "DNS record pointing to a deleted Azure resource",
        "Enregistrement DNS pointant vers une ressource Azure disparue",
        FindingCategory.PUBLIC_EXPOSURE,
        Severity.HIGH,
    )
    required_actions = (
        "Microsoft.Network/dnsZones/read",
        "Microsoft.Network/dnsZones/CNAME/read",
        "Microsoft.Network/publicIPAddresses/read",
        "Microsoft.ContainerInstance/containerGroups/read",
    )

    def __init__(self, exists: Exists = name_exists) -> None:
        self._exists = exists

    async def run(self, context: CheckContext) -> list[FindingDraft]:
        azure = self.caller(context)
        candidates: list[tuple[dict[str, Any], dict[str, Any], str]] = []
        for zone in await self.inventory(context).resources(azure, "dns_zones"):
            if str(properties(zone).get("zoneType", "Public")) != "Public":
                continue
            for record in await azure.require_list(f"{zone['id']}/CNAME", "2018-05-01"):
                cname = (properties(record).get("CNAMERecord") or {}).get("cname")
                target = str(cname or "").rstrip(".").lower()
                if target.endswith(CLAIMABLE_SUFFIXES):
                    candidates.append((zone, record, target))
        if not candidates:
            return []

        owned = await self._owned_names(context)
        drafts: list[FindingDraft] = []
        for zone, record, target in candidates:
            if target in owned:
                continue
            try:
                exists = await self._exists(target)
            except OSError as exc:
                raise CheckFailedError(
                    self.spec.id, "DnsLookupFailed", type(exc).__name__, partial=drafts
                ) from exc
            if not exists:
                drafts.append(self._draft(context, zone, record, target))
        return drafts

    async def _owned_names(self, context: CheckContext) -> set[str]:
        azure = self.caller(context)
        addresses = await self.inventory(context).everything(azure, "public_ips")
        names = [(properties(ip).get("dnsSettings") or {}).get("fqdn") for ip in addresses]
        groups = await azure.list_all(
            f"{azure.session.scope}/providers/Microsoft.ContainerInstance/containerGroups",
            "2023-05-01",
            absent=NOT_REGISTERED,
        )
        names += [(properties(g).get("ipAddress") or {}).get("fqdn") for g in groups or []]
        return {str(name).rstrip(".").lower() for name in names if name}

    def _draft(
        self, context: CheckContext, zone: dict[str, Any], record: dict[str, Any], target: str
    ) -> FindingDraft:
        zone_name, name = str(zone["name"]), str(record["name"])
        full_name = zone_name if name == "@" else f"{name}.{zone_name}"
        cost = not_billed(context.billing_currency, "DNS records are not billed one by one")
        return FindingDraft(
            resource=ResourceRef(
                resource_id=str(record["id"]).lower(),
                resource_type="azure_dns_record",
                name=full_name,
                tags=zone.get("tags") or None,
            ),
            monthly_cost=cost.money,
            monthly_saving=Money.zero(cost.money.currency),
            evidence={
                "zone": zone_name,
                "record_name": full_name,
                "record_type": "CNAME",
                "target": target,
                "ttl": properties(record).get("TTL"),
                "reason": "the target name no longer exists",
                "cost": cost.basis,
            },
            fix_guidance=FixGuidance(
                summary_en=f"Delete the DNS record {full_name}, which points to {target}.",
                summary_fr=f"Supprimer l'enregistrement DNS {full_name}, qui pointe vers {target}.",
                why_en=(
                    "The target no longer exists. Whoever creates it again serves content under "
                    "your domain: phishing, cookie theft, malware with your name on it."
                ),
                why_fr=(
                    "La cible n'existe plus. Quiconque la recrée sert du contenu sous votre "
                    "domaine : hameçonnage, vol de cookies, logiciels malveillants à votre nom."
                ),
                cli=(
                    f"az network dns record-set cname delete --name {q(name)} "
                    f"--zone-name {q(zone_name)} --resource-group {q(resource_group(zone['id']))} "
                    f"--subscription {q(context.account_identifier)} --yes"
                ),
                iac=iac(
                    f"# Remove the azurerm_dns_cname_record of {one_line(full_name)}, "
                    "then terraform apply",
                    f"// Remove the CNAME resource of {one_line(full_name)}. An incremental "
                    "deployment keeps it: run the az command too",
                ),
                downtime_risk=DowntimeRisk.NONE,
                reversible=False,
                prerequisites=[
                    "Keep a copy of the record (name, target and TTL are in the evidence).",
                    "If the name is still needed, create the target again in your subscription "
                    "first, then keep the record.",
                ],
                docs_url="https://learn.microsoft.com/azure/security/fundamentals/subdomain-takeover",
            ),
        )
