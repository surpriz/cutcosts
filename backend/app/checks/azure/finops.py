"""Azure waste and optimization controls (AZ-14 to AZ-28): public descriptions.

AZ-14 to AZ-19 reuse detections of the legacy scanner
(``app/providers/azure.py``), see ``waste.py``. AZ-20 is in ``commitments.py``,
AZ-21 to AZ-27 in ``unused.py``, AZ-28 in ``cosmos.py``.
"""

from app.checks.engine.base import ControlSpec
from app.domain.enums import ActionType, FindingCategory, Severity


def _spec(
    control_id: str,
    title_en: str,
    title_fr: str,
    action: ActionType = ActionType.DELETE,
    category: FindingCategory = FindingCategory.IDLE_RESOURCE,
) -> ControlSpec:
    # Low by default: waste costs money, it opens no hole. The ranking comes
    # from the saving in euros, not from the severity.
    return ControlSpec(
        id=control_id,
        provider="azure",
        title_en=title_en,
        title_fr=title_fr,
        action_type=action,
        finding_category=category,
        default_severity=Severity.LOW,
    )


UNATTACHED_DISK = _spec("AZ-14", "Unattached managed disk", "Disque managé non attaché")
UNUSED_PUBLIC_IP = _spec("AZ-15", "Unused public IP address", "Adresse IP publique inutilisée")
SNAPSHOT_WITHOUT_SOURCE = _spec(
    "AZ-16",
    "Snapshot older than 90 days whose source is gone",
    "Snapshot de plus de 90 jours sans disque source",
)
LOAD_BALANCER_WITHOUT_BACKEND = _spec(
    "AZ-17", "Load balancer with no backend", "Load balancer sans backend"
)
STOPPED_VM_STILL_BILLED = _spec(
    "AZ-18",
    "Virtual machine stopped but still billed",
    "Machine virtuelle arrêtée mais toujours facturée",
    ActionType.OPTIMIZE,
)
UNDERUSED_VM = _spec(
    "AZ-19",
    "Underused virtual machine (low CPU)",
    "Machine virtuelle sous-utilisée (CPU faible)",
    ActionType.OPTIMIZE,
    FindingCategory.RIGHTSIZING,
)
MISSING_RESERVATION = _spec(
    "AZ-20",
    "Steady usage without a reservation",
    "Usage stable sans réservation",
    ActionType.OPTIMIZE,
    FindingCategory.COMMITMENT,
)
EMPTY_APP_SERVICE_PLAN = _spec(
    "AZ-21", "App Service plan without any app", "Plan App Service sans aucune application"
)
DEALLOCATED_VM_WITH_DISKS = _spec(
    "AZ-22",
    "Virtual machine off for more than 30 days, disks still billed",
    "Machine virtuelle éteinte depuis plus de 30 jours, disques toujours facturés",
)
UNUSED_NAT_GATEWAY = _spec("AZ-23", "Unused NAT gateway", "NAT Gateway inutilisée")
GATEWAY_WITHOUT_BACKEND = _spec(
    "AZ-24", "Application Gateway with no backend", "Application Gateway sans backend"
)
IDLE_NETWORK_GATEWAY = _spec(
    "AZ-25",
    "VPN or ExpressRoute gateway without traffic",
    "Passerelle VPN ou ExpressRoute sans trafic",
)
IDLE_SQL_DATABASE = _spec(
    "AZ-26",
    "SQL database nobody connected to for 30 days",
    "Base SQL sans aucune connexion depuis 30 jours",
)
UNUSED_REDIS = _spec("AZ-27", "Unused Redis cache", "Cache Redis inutilisé")
OVERSIZED_COSMOS = _spec(
    "AZ-28",
    "Cosmos DB container with far too much throughput",
    "Conteneur Cosmos DB au débit très surdimensionné",
    ActionType.OPTIMIZE,
    FindingCategory.RIGHTSIZING,
)
