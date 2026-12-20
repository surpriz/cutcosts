"""Fix guidance of the AWS waste and optimization controls.

Commands are pre-filled with the real identifier and region. Every value
that comes from the customer account goes through ``shlex.quote``: a resource
name is data, never shell (master plan, rule 7.11).
"""

from shlex import quote

from app.domain.enums import DowntimeRisk
from app.domain.fix_guidance import FixGuidance, IacSnippets

_EBS_DELETE_DOCS = "https://docs.aws.amazon.com/ebs/latest/userguide/ebs-deleting-volume.html"
_EIP_DOCS = "https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/working-with-eips.html"
_SNAPSHOT_DOCS = "https://docs.aws.amazon.com/ebs/latest/userguide/ebs-deleting-snapshot.html"
_ELBV2_DOCS = (
    "https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-delete.html"
)
_CLB_DOCS = (
    "https://docs.aws.amazon.com/elasticloadbalancing/latest/classic/elb-getting-started.html"
)
_TERMINATE_DOCS = "https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/terminating-instances.html"
_RESIZE_DOCS = "https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/ec2-instance-resize.html"
_STOP_DOCS = "https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/Stop_Start.html"


def _tf_remove(block: str, identifier: str) -> str:
    return f"# Remove the {block} block that manages {identifier}, then terraform apply"


def _region(region: str) -> str:
    return f"--region {quote(region)}"


def unattached_volume(volume_id: str, region: str, age_days: int | None) -> FixGuidance:
    vid, reg = quote(volume_id), _region(region)
    since_en = f" for {age_days} days" if age_days is not None else ""
    since_fr = f" depuis {age_days} jours" if age_days is not None else ""
    return FixGuidance(
        summary_en=f"Delete the unattached EBS volume {volume_id} ({region}).",
        summary_fr=f"Supprimer le volume EBS non attaché {volume_id} ({region}).",
        why_en=(
            f"The volume has been attached to nothing{since_en}. "
            "Its storage is billed every month although no instance reads it."
        ),
        why_fr=(
            f"Le volume n'est attaché à rien{since_fr}. "
            "Son stockage est facturé chaque mois alors qu'aucune instance ne le lit."
        ),
        cli=f"aws ec2 delete-volume --volume-id {vid} {reg}",
        iac=IacSnippets(terraform=_tf_remove("aws_ebs_volume", volume_id)),
        downtime_risk=DowntimeRisk.NONE,
        reversible=False,
        prerequisites=[
            "Snapshot it first if the data may be needed: "
            f"aws ec2 create-snapshot --volume-id {vid} {reg} "
            '--description "Backup before deletion"'
        ],
        docs_url=_EBS_DELETE_DOCS,
    )


def unused_elastic_ip(
    allocation_id: str,
    region: str,
    public_ip: str | None,
    associated_instance_id: str | None,
) -> FixGuidance:
    aid, reg = quote(allocation_id), _region(region)
    address = public_ip or allocation_id
    prerequisites = [
        f"Check that no DNS record, allowlist or partner firewall still uses {address}: "
        "a released address is usually lost for good."
    ]
    if associated_instance_id:
        prerequisites.insert(
            0,
            f"Disassociate it from the stopped instance {associated_instance_id} first: "
            f"aws ec2 disassociate-address --association-id "
            f"$(aws ec2 describe-addresses --allocation-ids {aid} {reg} "
            "--query 'Addresses[0].AssociationId' --output text) "
            f"{reg}",
        )
    return FixGuidance(
        summary_en=f"Release the unused Elastic IP {address} ({region}).",
        summary_fr=f"Libérer l'Elastic IP inutilisée {address} ({region}).",
        why_en=(
            "AWS bills every public IPv4 address by the hour. "
            "This one serves no running resource."
        ),
        why_fr=(
            "AWS facture chaque adresse IPv4 publique à l'heure. "
            "Celle-ci ne sert aucune ressource en fonctionnement."
        ),
        cli=f"aws ec2 release-address --allocation-id {aid} {reg}",
        iac=IacSnippets(terraform=_tf_remove("aws_eip", allocation_id)),
        downtime_risk=DowntimeRisk.LOW if associated_instance_id else DowntimeRisk.NONE,
        reversible=False,
        prerequisites=prerequisites,
        docs_url=_EIP_DOCS,
    )


def snapshot_without_source(snapshot_id: str, region: str, age_days: int | None) -> FixGuidance:
    sid, reg = quote(snapshot_id), _region(region)
    age_en = f"{age_days} days old" if age_days is not None else "old"
    age_fr = f"vieux de {age_days} jours" if age_days is not None else "ancien"
    return FixGuidance(
        summary_en=f"Delete the EBS snapshot {snapshot_id} ({region}), whose source is gone.",
        summary_fr=(
            f"Supprimer le snapshot EBS {snapshot_id} ({region}), dont la ressource source "
            "n'existe plus."
        ),
        why_en=(
            f"The snapshot is {age_en} and the volume or instance it backed up was deleted. "
            "It is billed every month for a restore nobody is likely to run."
        ),
        why_fr=(
            f"Le snapshot est {age_fr} et le volume ou l'instance qu'il sauvegardait a été "
            "supprimé. Il est facturé chaque mois pour une restauration que personne ne "
            "lancera probablement."
        ),
        cli=f"aws ec2 delete-snapshot --snapshot-id {sid} {reg}",
        downtime_risk=DowntimeRisk.NONE,
        reversible=False,
        prerequisites=[
            "Check that no AMI uses it: aws ec2 describe-images --owners self "
            f"--filters Name=block-device-mapping.snapshot-id,Values={sid} {reg}",
            "If it must be kept for compliance, archive it instead (about 75% cheaper): "
            f"aws ec2 modify-snapshot-tier --snapshot-id {sid} --storage-tier archive {reg}",
        ],
        docs_url=_SNAPSHOT_DOCS,
    )


def load_balancer_without_target(
    identifier: str, region: str, lb_type: str, dns_name: str | None
) -> FixGuidance:
    reg = _region(region)
    if lb_type == "classic":
        cli = f"aws elb delete-load-balancer --load-balancer-name {quote(identifier)} {reg}"
        docs = _CLB_DOCS
        terraform_block = "aws_elb"
    else:
        cli = f"aws elbv2 delete-load-balancer --load-balancer-arn {quote(identifier)} {reg}"
        docs = _ELBV2_DOCS
        terraform_block = "aws_lb"
    target = dns_name if dns_name and dns_name != "N/A" else identifier
    prerequisites = [f"Check that no DNS record (Route 53 alias, CNAME) still points to {target}."]
    if lb_type != "classic":
        prerequisites.append(
            "If deletion protection is on, turn it off first: "
            f"aws elbv2 modify-load-balancer-attributes --load-balancer-arn {quote(identifier)} "
            f"--attributes Key=deletion_protection.enabled,Value=false {reg}"
        )
    return FixGuidance(
        summary_en=f"Delete the load balancer {identifier} ({region}), which has no target.",
        summary_fr=f"Supprimer le load balancer {identifier} ({region}), qui n'a aucune cible.",
        why_en=(
            "A load balancer is billed by the hour even when it routes nothing. "
            "This one has no listener or no healthy target behind it."
        ),
        why_fr=(
            "Un load balancer est facturé à l'heure même quand il ne route rien. "
            "Celui-ci n'a aucun listener ou aucune cible saine derrière lui."
        ),
        cli=cli,
        iac=IacSnippets(terraform=_tf_remove(terraform_block, identifier)),
        downtime_risk=DowntimeRisk.NONE,
        reversible=False,
        prerequisites=prerequisites,
        docs_url=docs,
    )


def long_stopped_instance(
    instance_id: str, region: str, stopped_days: int | None, volume_ids: list[str]
) -> FixGuidance:
    iid, reg = quote(instance_id), _region(region)
    since_en = f" for {stopped_days} days" if stopped_days is not None else ""
    since_fr = f" depuis {stopped_days} jours" if stopped_days is not None else ""
    prerequisites = [
        "Keep a restorable image first (the instance is stopped, nothing reboots): "
        f'aws ec2 create-image --instance-id {iid} --name "{instance_id}-before-termination" {reg}',
    ]
    if volume_ids:
        listed = ", ".join(volume_ids)
        prerequisites.append(
            f"Volumes {listed} survive termination when DeleteOnTermination is false: "
            "check them afterwards and delete those left behind."
        )
    return FixGuidance(
        summary_en=f"Terminate the instance {instance_id} ({region}), stopped{since_en}.",
        summary_fr=f"Résilier l'instance {instance_id} ({region}), arrêtée{since_fr}.",
        why_en=(
            "A stopped instance costs no compute, but its EBS volumes are still billed "
            "every month."
        ),
        why_fr=(
            "Une instance arrêtée ne coûte plus de calcul, mais ses volumes EBS sont "
            "toujours facturés chaque mois."
        ),
        cli=f"aws ec2 terminate-instances --instance-ids {iid} {reg}",
        iac=IacSnippets(terraform=_tf_remove("aws_instance", instance_id)),
        downtime_risk=DowntimeRisk.NONE,
        reversible=False,
        prerequisites=prerequisites,
        docs_url=_TERMINATE_DOCS,
    )


def oversized_instance(
    instance_id: str,
    region: str,
    current_type: str,
    recommended_type: str,
    avg_cpu: float | None,
) -> FixGuidance:
    iid, reg, new = quote(instance_id), _region(region), quote(recommended_type)
    cpu_en = f" (average CPU {avg_cpu}%)" if avg_cpu is not None else ""
    cpu_fr = f" (CPU moyen {avg_cpu} %)" if avg_cpu is not None else ""
    return FixGuidance(
        summary_en=(
            f"Resize the instance {instance_id} ({region}) from {current_type} "
            f"to {recommended_type}."
        ),
        summary_fr=(
            f"Redimensionner l'instance {instance_id} ({region}) de {current_type} "
            f"à {recommended_type}."
        ),
        why_en=f"The instance uses a small part of what it pays for{cpu_en}.",
        why_fr=f"L'instance n'utilise qu'une petite partie de ce qu'elle paie{cpu_fr}.",
        cli=(
            f"aws ec2 stop-instances --instance-ids {iid} {reg} && "
            f"aws ec2 wait instance-stopped --instance-ids {iid} {reg} && "
            f"aws ec2 modify-instance-attribute --instance-id {iid} "
            f"--instance-type Value={new} {reg} && "
            f"aws ec2 start-instances --instance-ids {iid} {reg}"
        ),
        iac=IacSnippets(terraform=f'instance_type = "{recommended_type}"'),
        downtime_risk=DowntimeRisk.MEDIUM,
        reversible=True,
        prerequisites=[
            "Plan a maintenance window: the instance stops and restarts.",
            "Without an Elastic IP, the public IP changes on restart.",
        ],
        docs_url=_RESIZE_DOCS,
    )


def idle_instance(instance_id: str, region: str, avg_cpu: float | None) -> FixGuidance:
    iid, reg = quote(instance_id), _region(region)
    cpu_en = f"{avg_cpu}% average CPU" if avg_cpu is not None else "almost no CPU"
    cpu_fr = f"{avg_cpu} % de CPU moyen" if avg_cpu is not None else "presque pas de CPU"
    return FixGuidance(
        summary_en=f"Stop the idle instance {instance_id} ({region}).",
        summary_fr=f"Arrêter l'instance inactive {instance_id} ({region}).",
        why_en=(
            f"The instance runs with {cpu_en} and almost no network traffic: "
            "its compute is billed for nothing."
        ),
        why_fr=(
            f"L'instance tourne avec {cpu_fr} et presque aucun trafic réseau : "
            "son calcul est facturé pour rien."
        ),
        cli=f"aws ec2 stop-instances --instance-ids {iid} {reg}",
        downtime_risk=DowntimeRisk.LOW,
        reversible=True,
        prerequisites=["Without an Elastic IP, the public IP changes when it starts again."],
        docs_url=_STOP_DOCS,
    )
