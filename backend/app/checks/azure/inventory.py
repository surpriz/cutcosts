"""What the subscription contains, listed once per scan and shared.

Several controls look at the same storage accounts or virtual machines. Listing
them once keeps the scan far from Azure's limits.
"""

from typing import Any

from app.checks.azure.client import AzureCaller

# kind -> (path under the subscription, API version)
LISTINGS: dict[str, tuple[str, str]] = {
    "storage_accounts": ("Microsoft.Storage/storageAccounts", "2023-05-01"),
    "disks": ("Microsoft.Compute/disks", "2024-03-02"),
    "snapshots": ("Microsoft.Compute/snapshots", "2024-03-02"),
    "virtual_machines": ("Microsoft.Compute/virtualMachines", "2024-07-01"),
    "network_security_groups": ("Microsoft.Network/networkSecurityGroups", "2024-05-01"),
    "public_ips": ("Microsoft.Network/publicIPAddresses", "2024-05-01"),
    "load_balancers": ("Microsoft.Network/loadBalancers", "2024-05-01"),
    "dns_zones": ("Microsoft.Network/dnsZones", "2018-05-01"),
    "sql_servers": ("Microsoft.Sql/servers", "2021-11-01"),
    "postgresql_servers": ("Microsoft.DBforPostgreSQL/flexibleServers", "2024-08-01"),
    "mysql_servers": ("Microsoft.DBforMySQL/flexibleServers", "2023-12-30"),
    "app_service_plans": ("Microsoft.Web/serverfarms", "2023-12-01"),
    "nat_gateways": ("Microsoft.Network/natGateways", "2024-05-01"),
    "application_gateways": ("Microsoft.Network/applicationGateways", "2024-05-01"),
    "redis_caches": ("Microsoft.Cache/redis", "2024-03-01"),
    "cosmos_accounts": ("Microsoft.DocumentDB/databaseAccounts", "2024-05-15"),
}

# Answers of a subscription where the service was never used.
NOT_REGISTERED = ("MissingSubscriptionRegistration", "SubscriptionNotRegistered")


class Inventory:
    def __init__(self) -> None:
        self._items: dict[str, list[dict[str, Any]]] = {}

    async def everything(self, azure: AzureCaller, kind: str) -> list[dict[str, Any]]:
        """All resources of a kind, even outside the resource groups to scan."""
        if kind not in self._items:
            path, version = LISTINGS[kind]
            self._items[kind] = (
                await azure.list_all(
                    f"{azure.session.scope}/providers/{path}", version, absent=NOT_REGISTERED
                )
                or []
            )
        return self._items[kind]

    async def resources(self, azure: AzureCaller, kind: str) -> list[dict[str, Any]]:
        """Resources of a kind the scan is allowed to report."""
        return [
            item
            for item in await self.everything(azure, kind)
            if azure.session.in_scope(str(item.get("id", "")))
        ]
