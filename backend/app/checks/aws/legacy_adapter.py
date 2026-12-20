"""Turn what the legacy AWS orphan scanner reports into finding drafts.

The scanner (``app/providers/aws.py``) is not rewritten. Each legacy result
is mapped to one of the AWS-14 to AWS-19 controls, or ignored when it belongs
to a detection that has no control yet (gp2 migration, NAT gateway, RDS...).
Those stay in the legacy tables only.

Amounts: the scanner estimates costs from AWS list prices, which are in USD
whatever the account's billing currency. They are stored as USD, their real
currency, and converted only for ranking and display.
"""

from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal
from typing import Any, Protocol

from app.checks.aws import fix_guidance as guidance
from app.checks.aws.finops import (
    LOAD_BALANCER_WITHOUT_TARGET,
    LONG_STOPPED_INSTANCE,
    SNAPSHOT_WITHOUT_SOURCE,
    UNATTACHED_VOLUME,
    UNDERUSED_INSTANCE,
    UNUSED_ELASTIC_IP,
)
from app.checks.engine.base import FindingDraft, ResourceRef
from app.domain.money import Money

ESTIMATE_CURRENCY = "USD"
MIN_SNAPSHOT_AGE_DAYS = 90
MIN_STOPPED_DAYS = 30
# Load balancer scenarios that mean "nothing to route to". "unhealthy_long_term"
# (targets exist but fail) and "never_used" (no traffic) are something else.
_NO_TARGET_LB_TYPES = frozenset({"no_listeners", "no_target_groups", "no_healthy_targets"})


class LegacyOrphan(Protocol):
    """Shape of ``app.providers.base.OrphanResourceData``."""

    resource_type: str
    resource_id: str
    resource_name: str | None
    region: str
    estimated_monthly_cost: float
    resource_metadata: dict[str, Any]


def _usd(value: Any) -> Money:
    amount = Decimal(str(value or 0)).quantize(Decimal("0.01"))
    return Money(max(amount, Decimal("0")), ESTIMATE_CURRENCY)


def _int(meta: Mapping[str, Any], key: str) -> int | None:
    value = meta.get(key)
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _float(meta: Mapping[str, Any], key: str) -> float | None:
    value = meta.get(key)
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _evidence(orphan: LegacyOrphan, **extra: Any) -> dict[str, Any]:
    return {
        "source": "legacy_orphan_scan",
        "legacy_resource_type": orphan.resource_type,
        "reason": orphan.resource_metadata.get("orphan_reason"),
        "region": orphan.region,
        "details": orphan.resource_metadata,
        **extra,
    }


def _tags(meta: Mapping[str, Any]) -> dict[str, Any] | None:
    tags = meta.get("tags")
    return tags if isinstance(tags, dict) and tags else None


def _ref(orphan: LegacyOrphan, resource_type: str) -> ResourceRef:
    return ResourceRef(
        resource_id=orphan.resource_id,
        resource_type=resource_type,
        region=orphan.region,
        name=orphan.resource_name,
        tags=_tags(orphan.resource_metadata),
    )


# --- one builder per legacy result type ------------------------------------


def _unattached_volume(orphan: LegacyOrphan) -> FindingDraft | None:
    meta = orphan.resource_metadata
    # The same scanner also reports volumes attached but idle: not AWS-14.
    if meta.get("orphan_type") != "unattached":
        return None
    cost = _usd(orphan.estimated_monthly_cost)
    return FindingDraft(
        resource=_ref(orphan, "ebs_volume"),
        monthly_cost=cost,
        monthly_saving=cost,
        evidence=_evidence(orphan),
        fix_guidance=guidance.unattached_volume(
            orphan.resource_id, orphan.region, _int(meta, "age_days")
        ),
    )


def _unused_elastic_ip(orphan: LegacyOrphan) -> FindingDraft | None:
    meta = orphan.resource_metadata
    cost = _usd(orphan.estimated_monthly_cost)
    return FindingDraft(
        resource=_ref(orphan, "elastic_ip"),
        monthly_cost=cost,
        monthly_saving=cost,
        evidence=_evidence(orphan),
        fix_guidance=guidance.unused_elastic_ip(
            orphan.resource_id,
            orphan.region,
            meta.get("public_ip"),
            meta.get("associated_instance_id"),
        ),
    )


def _snapshot(orphan: LegacyOrphan, source_gone: bool) -> FindingDraft | None:
    meta = orphan.resource_metadata
    age_days = _int(meta, "age_days")
    if not source_gone or age_days is None or age_days < MIN_SNAPSHOT_AGE_DAYS:
        return None
    cost = _usd(orphan.estimated_monthly_cost)
    return FindingDraft(
        resource=_ref(orphan, "ebs_snapshot"),
        monthly_cost=cost,
        monthly_saving=cost,
        evidence=_evidence(orphan),
        fix_guidance=guidance.snapshot_without_source(orphan.resource_id, orphan.region, age_days),
    )


def _orphaned_snapshot(orphan: LegacyOrphan) -> FindingDraft | None:
    # "idle_volume_snapshot" means the source volume still exists.
    meta = orphan.resource_metadata
    return _snapshot(orphan, meta.get("orphan_type") == "volume_deleted")


def _deleted_instance_snapshot(orphan: LegacyOrphan) -> FindingDraft | None:
    # Some of the instances may still run: only "all deleted" means no source.
    return _snapshot(orphan, orphan.resource_metadata.get("all_instances_deleted") is True)


def _load_balancer(orphan: LegacyOrphan, account_id: str) -> FindingDraft | None:
    meta = orphan.resource_metadata
    if meta.get("orphan_type") not in _NO_TARGET_LB_TYPES:
        return None
    if (_int(meta, "healthy_target_count") or 0) > 0:
        return None
    cost = _usd(orphan.estimated_monthly_cost)
    ref = _ref(orphan, "load_balancer")
    if meta.get("type") == "classic":
        # The scanner names a Classic LB by its name, unique per region only.
        # Its ARN is unique per account, like every other resource id here.
        arn = (
            f"arn:aws:elasticloadbalancing:{orphan.region}:{account_id}"
            f":loadbalancer/{orphan.resource_id}"
        )
        ref = ResourceRef(
            resource_id=arn,
            resource_type=ref.resource_type,
            region=ref.region,
            name=orphan.resource_name or orphan.resource_id,
            tags=ref.tags,
        )
    return FindingDraft(
        resource=ref,
        monthly_cost=cost,
        monthly_saving=cost,
        evidence=_evidence(orphan),
        fix_guidance=guidance.load_balancer_without_target(
            orphan.resource_id,
            orphan.region,
            str(meta.get("type") or ""),
            meta.get("dns_name"),
        ),
    )


def _oversized_instance(orphan: LegacyOrphan) -> FindingDraft | None:
    meta = orphan.resource_metadata
    current_type = meta.get("instance_type")
    recommended_type = meta.get("recommended_type")
    saving = _usd(meta.get("monthly_savings"))
    if not current_type or not recommended_type or recommended_type == current_type:
        return None
    if saving.amount <= 0:
        return None
    return FindingDraft(
        resource=_ref(orphan, "ec2_instance"),
        monthly_cost=_usd(meta.get("current_monthly_cost")),
        monthly_saving=saving,
        evidence=_evidence(orphan),
        fix_guidance=guidance.oversized_instance(
            orphan.resource_id,
            orphan.region,
            str(current_type),
            str(recommended_type),
            _float(meta, "avg_cpu_30d"),
        ),
    )


def _idle_instance(orphan: LegacyOrphan) -> FindingDraft | None:
    cost = _usd(orphan.estimated_monthly_cost)
    if cost.amount <= 0:
        return None
    return FindingDraft(
        resource=_ref(orphan, "ec2_instance"),
        monthly_cost=cost,
        monthly_saving=cost,
        evidence=_evidence(orphan),
        fix_guidance=guidance.idle_instance(
            orphan.resource_id, orphan.region, _float(orphan.resource_metadata, "avg_cpu_percent")
        ),
    )


_Builder = Callable[[LegacyOrphan, str], FindingDraft | None]


def _ignore_account(
    build: Callable[[LegacyOrphan], FindingDraft | None],
) -> _Builder:
    return lambda orphan, _account_id: build(orphan)


# legacy resource_type -> (control id, builder). AWS-18 is built apart: it
# folds the stopped instance and the volumes attached to it.
_BUILDERS: dict[str, tuple[str, _Builder]] = {
    "ebs_volume_unattached": (UNATTACHED_VOLUME.id, _ignore_account(_unattached_volume)),
    "elastic_ip_unassociated": (UNUSED_ELASTIC_IP.id, _ignore_account(_unused_elastic_ip)),
    "elastic_ip_never_used": (UNUSED_ELASTIC_IP.id, _ignore_account(_unused_elastic_ip)),
    "ebs_snapshot_orphaned": (SNAPSHOT_WITHOUT_SOURCE.id, _ignore_account(_orphaned_snapshot)),
    "ebs_snapshot_from_deleted_instance": (
        SNAPSHOT_WITHOUT_SOURCE.id,
        _ignore_account(_deleted_instance_snapshot),
    ),
    "load_balancer": (LOAD_BALANCER_WITHOUT_TARGET.id, _load_balancer),
    "ec2_instance_oversized": (UNDERUSED_INSTANCE.id, _ignore_account(_oversized_instance)),
    "ec2_instance_idle_running": (UNDERUSED_INSTANCE.id, _ignore_account(_idle_instance)),
}


def _long_stopped_instances(orphans: list[LegacyOrphan]) -> list[FindingDraft]:
    volumes_by_instance: dict[tuple[str, str], list[LegacyOrphan]] = {}
    for orphan in orphans:
        if orphan.resource_type == "ebs_volume_on_stopped_instance":
            instance_id = orphan.resource_metadata.get("attached_instance_id")
            if instance_id:
                volumes_by_instance.setdefault((orphan.region, instance_id), []).append(orphan)

    drafts: list[FindingDraft] = []
    for orphan in orphans:
        if orphan.resource_type != "ec2_instance_stopped":
            continue
        meta = orphan.resource_metadata
        stopped_days = _int(meta, "stopped_days")
        if stopped_days is None or stopped_days < MIN_STOPPED_DAYS:
            continue
        volumes = volumes_by_instance.get((orphan.region, orphan.resource_id), [])
        if volumes:
            # Real per-volume costs from the volume scan.
            cost = _usd(sum(Decimal(str(v.estimated_monthly_cost or 0)) for v in volumes))
        else:
            # The instance scan's own estimate, from its block device mappings.
            cost = _usd(orphan.estimated_monthly_cost)
        if cost.amount <= 0:
            continue  # no volume attached: nothing billed, not AWS-18
        volume_ids = sorted({v.resource_id for v in volumes})
        drafts.append(
            FindingDraft(
                resource=_ref(orphan, "ec2_instance"),
                monthly_cost=cost,
                monthly_saving=cost,
                evidence=_evidence(orphan, attached_volume_ids=volume_ids),
                fix_guidance=guidance.long_stopped_instance(
                    orphan.resource_id, orphan.region, stopped_days, volume_ids
                ),
            )
        )
    return drafts


def adapt_aws_orphans(
    orphans: Iterable[LegacyOrphan], account_id: str
) -> dict[str, list[FindingDraft]]:
    """Group the legacy results into drafts per control id.

    One resource gives at most one draft per control: when two legacy
    scenarios flag the same resource for the same control (an instance both
    idle and oversized, an Elastic IP both unassociated and never used), the
    one with the larger saving is kept.
    """
    items = list(orphans)
    best: dict[tuple[str, str, str], FindingDraft] = {}

    def keep(control_id: str, draft: FindingDraft) -> None:
        key = (control_id, draft.resource.resource_type, draft.resource.resource_id)
        current = best.get(key)
        if current is None or draft.monthly_saving.amount > current.monthly_saving.amount:
            best[key] = draft

    for orphan in items:
        entry = _BUILDERS.get(orphan.resource_type)
        if entry is None:
            continue
        control_id, build = entry
        draft = build(orphan, account_id)
        if draft is not None:
            keep(control_id, draft)

    for draft in _long_stopped_instances(items):
        keep(LONG_STOPPED_INSTANCE.id, draft)

    grouped: dict[str, list[FindingDraft]] = {}
    for (control_id, _, _), draft in best.items():
        grouped.setdefault(control_id, []).append(draft)
    return grouped
