"""Native Azure controls (V1-10). They register themselves in the default registry."""

from app.checks.azure.access import ApplicationOwner, TooManyOwners
from app.checks.azure.commitments import MissingReservation
from app.checks.azure.common import AzureCheck
from app.checks.azure.cosmos import OversizedCosmosContainer
from app.checks.azure.dangling_dns import DanglingDnsRecord
from app.checks.azure.databases import MissingEncryption, OpenDatabaseServer
from app.checks.azure.disk_exports import DiskExportLink
from app.checks.azure.monitoring import ActivityLogNotExported, DefenderDisabled
from app.checks.azure.network import OpenDatabasePort, OpenRemoteAdmin
from app.checks.azure.secrets import ContainerPlaintextSecret
from app.checks.azure.storage import OldStorageKey, PublicBlobContainer
from app.checks.azure.unused import (
    DeallocatedVmWithDisks,
    EmptyAppServicePlan,
    GatewayWithoutBackend,
    IdleNetworkGateway,
    IdleSqlDatabase,
    UnusedNatGateway,
    UnusedRedis,
)
from app.checks.azure.waste import (
    LoadBalancerWithoutBackend,
    SnapshotWithoutSource,
    StoppedVmStillBilled,
    UnattachedDisk,
    UnderusedVm,
    UnusedPublicIp,
)
from app.checks.engine.registry import CheckRegistry, registry

# Order of execution too: a few quick calls first, the waste scans last.
AZURE_CHECKS: tuple[type[AzureCheck], ...] = (
    TooManyOwners,
    ApplicationOwner,
    ActivityLogNotExported,
    DefenderDisabled,
    OpenRemoteAdmin,
    OpenDatabasePort,
    PublicBlobContainer,
    OldStorageKey,
    DiskExportLink,
    OpenDatabaseServer,
    MissingEncryption,
    ContainerPlaintextSecret,
    DanglingDnsRecord,
    MissingReservation,
    EmptyAppServicePlan,
    DeallocatedVmWithDisks,
    UnusedNatGateway,
    GatewayWithoutBackend,
    IdleNetworkGateway,
    IdleSqlDatabase,
    UnusedRedis,
    OversizedCosmosContainer,
    UnattachedDisk,
    UnusedPublicIp,
    SnapshotWithoutSource,
    LoadBalancerWithoutBackend,
    StoppedVmStillBilled,
    UnderusedVm,
)


def register_azure_checks(target: CheckRegistry = registry) -> None:
    """Idempotent: importing this package twice registers nothing twice."""
    for check_class in AZURE_CHECKS:
        if check_class.spec.id not in target:
            target.register(check_class())


register_azure_checks()

__all__ = ["AZURE_CHECKS", "AzureCheck", "register_azure_checks"]
