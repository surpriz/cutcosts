"""Azure waste and optimization controls (AZ-14 to AZ-20): public descriptions.

AZ-14 to AZ-19 reuse detections of the legacy scanner
(``app/providers/azure.py``), see ``waste.py``. AZ-20 is in ``commitments.py``.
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
