"""Fix guidance of the Azure waste controls (AZ-14 to AZ-19).

Commands are pre-filled with the real names. Every value from the customer
subscription is quoted in commands and cleaned in snippets (rule 7.11).
"""

from typing import Any

from app.checks.azure.common import iac, one_line, q, resource_group
from app.checks.azure.vm_sizing import Usage, VmSize
from app.domain.enums import DowntimeRisk
from app.domain.fix_guidance import FixGuidance, IacSnippets

_DOCS = "https://learn.microsoft.com/azure"


def _where(item: dict[str, Any], subscription: str) -> str:
    return (
        f"--name {q(str(item['name']))} --resource-group {q(resource_group(item['id']))} "
        f"--subscription {q(subscription)}"
    )


def _remove(terraform_block: str, bicep_type: str, name: str) -> IacSnippets:
    shown = one_line(name)
    return iac(
        f"# Remove the {terraform_block} block of {shown}, then terraform apply",
        f"// Remove the {bicep_type} resource of {shown}. An incremental deployment keeps it: "
        "run the az command too",
    )


def unattached_disk(disk: dict[str, Any], subscription: str, since: str | None) -> FixGuidance:
    name, where = str(disk["name"]), _where(disk, subscription)
    group = q(resource_group(disk["id"]))
    return FixGuidance(
        summary_en=f"Delete the unattached disk {name}.",
        summary_fr=f"Supprimer le disque non attaché {name}.",
        why_en=(
            f"No machine uses this disk{f' since {since}' if since else ''}. "
            "Azure bills its full size every month anyway."
        ),
        why_fr=(
            f"Aucune machine n'utilise ce disque{f' depuis le {since}' if since else ''}. "
            "Azure facture quand même toute sa taille chaque mois."
        ),
        cli=f"az disk delete {where} --yes",
        iac=_remove("azurerm_managed_disk", "Microsoft.Compute/disks", name),
        downtime_risk=DowntimeRisk.NONE,
        reversible=False,
        prerequisites=[
            "Keep a snapshot first if the data may be needed: "
            f"az snapshot create --name {q(name[:60] + '-backup')} --resource-group {group} "
            f"--source {q(disk['id'])} --sku Standard_LRS --subscription {q(subscription)}",
        ],
        docs_url=f"{_DOCS}/virtual-machines/disks-find-unattached-portal",
    )


def unused_public_ip(address: dict[str, Any], subscription: str, value: str | None) -> FixGuidance:
    name = str(address["name"])
    shown = value or name
    return FixGuidance(
        summary_en=f"Delete the unused public IP address {name} ({shown}).",
        summary_fr=f"Supprimer l'adresse IP publique inutilisée {name} ({shown}).",
        why_en="Azure bills a reserved public address by the hour. This one serves nothing.",
        why_fr=("Azure facture une adresse publique réservée à l'heure. Celle-ci ne sert à rien."),
        cli=f"az network public-ip delete {_where(address, subscription)}",
        iac=_remove("azurerm_public_ip", "Microsoft.Network/publicIPAddresses", name),
        downtime_risk=DowntimeRisk.NONE,
        reversible=False,
        prerequisites=[
            f"Check that no DNS record, allowlist or partner firewall still uses {shown}: "
            "a deleted address is lost for good."
        ],
        docs_url=f"{_DOCS}/virtual-network/ip-services/virtual-network-public-ip-address",
    )


def snapshot_without_source(
    snapshot: dict[str, Any], subscription: str, age_days: int
) -> FixGuidance:
    name = str(snapshot["name"])
    return FixGuidance(
        summary_en=f"Delete the snapshot {name}, whose disk is gone.",
        summary_fr=f"Supprimer le snapshot {name}, dont le disque n'existe plus.",
        why_en=(
            f"This copy is {age_days} days old and the disk it came from was deleted. It is "
            "billed every month for a restore nobody is likely to run."
        ),
        why_fr=(
            f"Cette copie a {age_days} jours et le disque d'origine a été supprimé. Elle est "
            "facturée chaque mois pour une restauration que personne ne lancera probablement."
        ),
        cli=f"az snapshot delete {_where(snapshot, subscription)}",
        iac=_remove("azurerm_snapshot", "Microsoft.Compute/snapshots", name),
        downtime_risk=DowntimeRisk.NONE,
        reversible=False,
        prerequisites=[
            "It may be the last copy of this data. Ask its owner, and check how long you must "
            "keep it (contracts, accounting) before deleting."
        ],
        docs_url=f"{_DOCS}/virtual-machines/snapshot-copy-managed-disk",
    )


def load_balancer_without_backend(balancer: dict[str, Any], subscription: str) -> FixGuidance:
    name = str(balancer["name"])
    return FixGuidance(
        summary_en=f"Delete the load balancer {name}, which has no machine behind it.",
        summary_fr=f"Supprimer le load balancer {name}, qui n'a aucune machine derrière lui.",
        why_en="It is billed by the hour as soon as it has a rule, even when it routes nothing.",
        why_fr=("Il est facturé à l'heure dès qu'il a une règle, même quand il ne route rien."),
        cli=f"az network lb delete {_where(balancer, subscription)}",
        iac=_remove("azurerm_lb", "Microsoft.Network/loadBalancers", name),
        downtime_risk=DowntimeRisk.LOW,
        reversible=False,
        prerequisites=[
            "Check that it is not waiting for machines (scale set at zero, planned launch).",
            "Keep its configuration: "
            f"az network lb show {_where(balancer, subscription)} > load-balancer.json",
            "Its public IP address stays and is billed apart: delete it too if nothing uses it.",
        ],
        docs_url=f"{_DOCS}/load-balancer/load-balancer-overview",
    )


def stopped_vm(vm: dict[str, Any], subscription: str) -> FixGuidance:
    name = str(vm["name"])
    return FixGuidance(
        summary_en=f"Deallocate the stopped virtual machine {name}.",
        summary_fr=f"Désallouer la machine virtuelle arrêtée {name}.",
        why_en=(
            'The machine was shut down from inside, so Azure still holds its hardware ("stopped" '
            'instead of "deallocated") and bills it as if it were running.'
        ),
        why_fr=(
            "La machine a été éteinte de l'intérieur : Azure lui réserve toujours son matériel "
            "(« arrêtée » au lieu de « désallouée ») et la facture comme si elle tournait."
        ),
        cli=f"az vm deallocate {_where(vm, subscription)}",
        iac=iac(
            "# No Terraform setting for this: run the az command. To avoid it next time:\n"
            'resource "azurerm_dev_test_global_vm_shutdown_schedule" "nightly" {\n'
            "  virtual_machine_id    = azurerm_linux_virtual_machine.vm.id\n"
            "  location              = azurerm_resource_group.main.location\n"
            '  daily_recurrence_time = "1900"\n'
            '  timezone              = "Romance Standard Time"\n'
            "  notification_settings {\n    enabled = false\n  }\n}",
            "// No Bicep setting for this: run the az command. To avoid it next time:\n"
            "resource nightly 'Microsoft.DevTestLab/schedules@2018-09-15' = {\n"
            "  name: 'shutdown-computevm-${vm.name}' // your machine resource\n"
            "  location: vm.location\n  properties: {\n    status: 'Enabled'\n"
            "    taskType: 'ComputeVmShutdownTask'\n    dailyRecurrence: { time: '1900' }\n"
            "    timeZoneId: 'Romance Standard Time'\n    targetResourceId: vm.id\n  }\n}",
        ),
        downtime_risk=DowntimeRisk.LOW,
        reversible=True,
        prerequisites=[
            "The temporary disk is erased, and a dynamic public IP changes at the next start.",
        ],
        docs_url=f"{_DOCS}/virtual-machines/states-billing",
    )


def underused_vm(
    vm: dict[str, Any], subscription: str, now: VmSize, new: VmSize, usage: Usage
) -> FixGuidance:
    name = str(vm["name"])
    prerequisites = ["Plan a maintenance window: the machine restarts."]
    if usage.lowest_free_memory_gb is None:
        prerequisites.append(
            f"Memory use is not measured on this machine. Check that it fits in "
            f"{new.memory_gb:g} GB before resizing."
        )
    return FixGuidance(
        summary_en=f"Resize the virtual machine {name} from {now.name} to {new.name}.",
        summary_fr=f"Redimensionner la machine virtuelle {name} de {now.name} à {new.name}.",
        why_en=(
            f"Over {usage.hours // 24} days, its processor was used at {usage.average_cpu:g} % on "
            f"average and {usage.peak_cpu:g} % at peak. Half the size is enough."
        ),
        why_fr=(
            f"Sur {usage.hours // 24} jours, son processeur a été utilisé à "
            f"{usage.average_cpu:g} % en moyenne et {usage.peak_cpu:g} % en pointe. "
            "Une taille deux fois plus petite suffit."
        ),
        cli=f"az vm resize {_where(vm, subscription)} --size {q(new.name)}",
        iac=iac(
            f'# In the azurerm_linux_virtual_machine or _windows_ block\nsize = "{new.name}"',
            "// In Microsoft.Compute/virtualMachines\nproperties: {\n"
            f"  hardwareProfile: {{\n    vmSize: '{new.name}'\n  }}\n}}",
        ),
        downtime_risk=DowntimeRisk.MEDIUM,
        reversible=True,
        prerequisites=prerequisites,
        docs_url=f"{_DOCS}/virtual-machines/sizes/resize-vm",
    )
