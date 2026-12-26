"""AWS waste and optimization controls (AWS-14 to AWS-22).

Except AWS-20 to AWS-22, these detections already exist in the legacy orphan scanner
(``app/providers/aws.py``). They are not rewritten: ``legacy_adapter`` turns
what the scanner reports into findings of the controls declared here.
"""

from app.checks.engine.base import ControlSpec
from app.domain.enums import ActionType, FindingCategory, Severity


def _waste(control_id: str, title_en: str, title_fr: str) -> ControlSpec:
    # Low by default: waste costs money, it opens no hole. The ranking comes
    # from the saving in euros, not from the severity.
    return ControlSpec(
        id=control_id,
        provider="aws",
        title_en=title_en,
        title_fr=title_fr,
        action_type=ActionType.DELETE,
        finding_category=FindingCategory.IDLE_RESOURCE,
        default_severity=Severity.LOW,
    )


UNATTACHED_VOLUME = _waste("AWS-14", "Unattached EBS volume", "Volume EBS non attaché")
UNUSED_ELASTIC_IP = _waste("AWS-15", "Unused Elastic IP", "Elastic IP non utilisée")
SNAPSHOT_WITHOUT_SOURCE = _waste(
    "AWS-16",
    "Snapshot older than 90 days whose source is gone",
    "Snapshot de plus de 90 jours sans ressource source",
)
LOAD_BALANCER_WITHOUT_TARGET = _waste(
    "AWS-17", "Load balancer with no target", "Load balancer sans cible"
)
LONG_STOPPED_INSTANCE = _waste(
    "AWS-18",
    "Instance stopped for more than 30 days with volumes attached",
    "Instance arrêtée depuis plus de 30 jours avec volumes attachés",
)
UNDERUSED_INSTANCE = ControlSpec(
    id="AWS-19",
    provider="aws",
    title_en="Underused instance (low average CPU)",
    title_fr="Instance sous-utilisée (CPU moyen faible)",
    action_type=ActionType.OPTIMIZE,
    finding_category=FindingCategory.RIGHTSIZING,
    default_severity=Severity.LOW,
)
# Not from the legacy scanner: see ``commitments.py``.
MISSING_COMMITMENT = ControlSpec(
    id="AWS-20",
    provider="aws",
    title_en="Steady usage without a Savings Plan or Reserved Instance",
    title_fr="Ressource stable sans Savings Plan ni instance réservée",
    action_type=ActionType.OPTIMIZE,
    finding_category=FindingCategory.COMMITMENT,
    default_severity=Severity.LOW,
)

# Not from the legacy scanner either: see ``fargate.py`` and ``eks_spot.py``.
OVERSIZED_FARGATE_SERVICE = ControlSpec(
    id="AWS-21",
    provider="aws",
    title_en="Fargate service larger than its measured peak",
    title_fr="Service Fargate plus grand que son pic mesuré",
    action_type=ActionType.OPTIMIZE,
    finding_category=FindingCategory.RIGHTSIZING,
    default_severity=Severity.LOW,
)
NON_PRODUCTION_NODES_ON_DEMAND = ControlSpec(
    id="AWS-22",
    provider="aws",
    title_en="Non-production EKS nodes not using Spot",
    title_fr="Nœuds EKS hors production sans Spot",
    action_type=ActionType.OPTIMIZE,
    finding_category=FindingCategory.COMMITMENT,
    default_severity=Severity.LOW,
)

AWS_FINOPS_CONTROLS: tuple[ControlSpec, ...] = (
    UNATTACHED_VOLUME,
    UNUSED_ELASTIC_IP,
    SNAPSHOT_WITHOUT_SOURCE,
    LOAD_BALANCER_WITHOUT_TARGET,
    LONG_STOPPED_INSTANCE,
    UNDERUSED_INSTANCE,
    MISSING_COMMITMENT,
    OVERSIZED_FARGATE_SERVICE,
    NON_PRODUCTION_NODES_ON_DEMAND,
)

# Legacy scan methods whose complete run proves a finding is gone. A control
# is resolved in a region only if none of its sources was incomplete there
# (API error swallowed, or detection disabled by the user).
# AWS-18 depends on the stopped instances scan only: the volume scan refines
# the cost, it does not decide whether the problem exists.
CONTROL_SOURCES: dict[str, frozenset[str]] = {
    UNATTACHED_VOLUME.id: frozenset({"scan_unattached_volumes"}),
    UNUSED_ELASTIC_IP.id: frozenset({"scan_unassigned_ips", "scan_never_used_eips"}),
    SNAPSHOT_WITHOUT_SOURCE.id: frozenset(
        {"scan_orphaned_snapshots", "scan_snapshots_from_deleted_instances"}
    ),
    LOAD_BALANCER_WITHOUT_TARGET.id: frozenset({"scan_unused_load_balancers"}),
    LONG_STOPPED_INSTANCE.id: frozenset({"scan_stopped_instances"}),
    UNDERUSED_INSTANCE.id: frozenset({"scan_oversized_instances", "scan_idle_running_instances"}),
}
