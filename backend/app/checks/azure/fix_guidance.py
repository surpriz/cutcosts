"""Fix guidance of the Azure waste controls (AZ-14 to AZ-19, AZ-21 to AZ-28).

Commands are pre-filled with the real names. Every value from the customer
subscription is quoted in commands and cleaned in snippets (rule 7.11).
"""

import re
from typing import Any

from app.checks.azure.common import iac, last_segment, one_line, q, resource_group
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


def empty_app_service_plan(plan: dict[str, Any], subscription: str) -> FixGuidance:
    name = str(plan["name"])
    return FixGuidance(
        summary_en=f"Delete the App Service plan {name}, which hosts no app.",
        summary_fr=f"Supprimer le plan App Service {name}, qui n'héberge aucune application.",
        why_en="Azure bills the plan, not the apps: empty, it costs as much as full.",
        why_fr="Azure facture le plan, pas les applications : vide, il coûte autant que plein.",
        cli=f"az appservice plan delete {_where(plan, subscription)} --yes",
        iac=_remove("azurerm_service_plan", "Microsoft.Web/serverfarms", name),
        downtime_risk=DowntimeRisk.NONE,
        reversible=False,
        prerequisites=[
            "Check that no deployment is about to use it. There is nothing to back up: a plan "
            "holds no data and can be created again."
        ],
        docs_url=f"{_DOCS}/app-service/overview-hosting-plans",
    )


def deallocated_vm(
    vm: dict[str, Any], disk_ids: list[str], subscription: str, days: int
) -> FixGuidance:
    name, group = str(vm["name"]), q(resource_group(vm["id"]))
    disks = " ".join(q(disk_id) for disk_id in disk_ids)
    return FixGuidance(
        summary_en=f"Delete the virtual machine {name} and its disks, off for {days} days.",
        summary_fr=f"Supprimer la machine virtuelle {name} et ses disques, éteinte depuis "
        f"{days} jours.",
        why_en="A machine that is off costs nothing, but Azure bills its disks at full size.",
        why_fr="Une machine éteinte ne coûte rien, mais Azure facture ses disques en entier.",
        cli=f"az vm delete {_where(vm, subscription)} --yes && az disk delete --ids {disks} --yes",
        iac=_remove("azurerm_linux_virtual_machine", "Microsoft.Compute/virtualMachines", name),
        downtime_risk=DowntimeRisk.LOW,
        reversible=False,
        prerequisites=[
            "Ask its owner: a machine can be kept off on purpose (yearly closing, rescue).",
            *(
                "Keep a snapshot of each disk first, billed far less than the disk: "
                f"az snapshot create --name {q(last_segment(disk_id)[:60] + '-backup')} "
                f"--resource-group {group} --source {q(disk_id)} --sku Standard_LRS "
                f"--subscription {q(subscription)}"
                for disk_id in disk_ids
            ),
        ],
        docs_url=f"{_DOCS}/virtual-machines/states-billing",
    )


def unused_nat_gateway(gateway: dict[str, Any], subscription: str, attached: bool) -> FixGuidance:
    name = str(gateway["name"])
    steps = ["Its public IP address stays and is billed apart: delete it too if nothing uses it."]
    if attached:
        steps.insert(
            0,
            "Detach it from each subnet first: az network vnet subnet update "
            "--ids <subnet id> --remove natGateway. Check that no yearly or rescue job needs it.",
        )
    return FixGuidance(
        summary_en=f"Delete the NAT gateway {name}, which carries no traffic.",
        summary_fr=f"Supprimer la NAT Gateway {name}, qui ne fait passer aucun trafic.",
        why_en=(
            "It is billed by the hour. "
            + ("Not one packet in 30 days." if attached else "No subnet uses it.")
        ),
        why_fr=(
            "Elle est facturée à l'heure. "
            + ("Pas un paquet en 30 jours." if attached else "Aucun sous-réseau ne l'utilise.")
        ),
        cli=f"az network nat gateway delete {_where(gateway, subscription)}",
        iac=_remove("azurerm_nat_gateway", "Microsoft.Network/natGateways", name),
        downtime_risk=DowntimeRisk.LOW if attached else DowntimeRisk.NONE,
        reversible=False,
        prerequisites=steps,
        docs_url=f"{_DOCS}/nat-gateway/nat-overview",
    )


def gateway_without_backend(gateway: dict[str, Any], subscription: str) -> FixGuidance:
    name, where = str(gateway["name"]), _where(gateway, subscription)
    return FixGuidance(
        summary_en=f"Delete the Application Gateway {name}, which has no server behind it.",
        summary_fr=f"Supprimer l'Application Gateway {name}, qui n'a aucun serveur derrière elle.",
        why_en="It is billed by the hour, and every request it receives can only fail.",
        why_fr="Elle est facturée à l'heure, et toute requête qu'elle reçoit ne peut qu'échouer.",
        cli=f"az network application-gateway delete {where}",
        iac=_remove("azurerm_application_gateway", "Microsoft.Network/applicationGateways", name),
        downtime_risk=DowntimeRisk.LOW,
        reversible=False,
        prerequisites=[
            "Check that it is not waiting for servers (planned launch).",
            "Keep its configuration: "
            f"az network application-gateway show {where} > application-gateway.json",
            "Its public IP address stays and is billed apart: delete it too if nothing uses it.",
        ],
        docs_url=f"{_DOCS}/application-gateway/overview",
    )


def idle_network_gateway(gateway: dict[str, Any], subscription: str) -> FixGuidance:
    name, where = str(gateway["name"]), _where(gateway, subscription)
    return FixGuidance(
        summary_en=f"Delete the network gateway {name}, which connects nothing.",
        summary_fr=f"Supprimer la passerelle réseau {name}, qui ne relie rien.",
        why_en="It is billed by the hour. No connection is up and no traffic went through it.",
        why_fr="Elle est facturée à l'heure. Aucune connexion n'est active et rien n'y passe.",
        cli=f"az network vnet-gateway delete {where}",
        iac=_remove(
            "azurerm_virtual_network_gateway", "Microsoft.Network/virtualNetworkGateways", name
        ),
        downtime_risk=DowntimeRisk.LOW,
        reversible=False,
        prerequisites=[
            "Check that it is not a rescue line: creating one again takes up to 45 minutes and "
            "gives another public address.",
            f"Keep its configuration: az network vnet-gateway show {where} > gateway.json",
            "Delete its connections first if any is left: az network vpn-connection list "
            f"--resource-group {q(resource_group(gateway['id']))} --subscription {q(subscription)}",
        ],
        docs_url=f"{_DOCS}/vpn-gateway/vpn-gateway-about-vpngateways",
    )


def idle_sql_database(database: dict[str, Any], subscription: str) -> FixGuidance:
    name = str(database["name"])
    server = re.search(r"/servers/([^/]+)/", str(database["id"]), re.IGNORECASE)
    target = (
        f"--name {q(name)} --server {q(server.group(1) if server else '')} "
        f"--resource-group {q(resource_group(database['id']))} --subscription {q(subscription)}"
    )
    return FixGuidance(
        summary_en=f"Delete the SQL database {name}, unused for 30 days.",
        summary_fr=f"Supprimer la base SQL {name}, inutilisée depuis 30 jours.",
        why_en="Nobody connected to it in 30 days. Azure bills its capacity all the same.",
        why_fr="Personne ne s'y est connecté en 30 jours. Azure facture quand même sa capacité.",
        cli=f"az sql db delete {target} --yes",
        iac=_remove("azurerm_mssql_database", "Microsoft.Sql/servers/databases", name),
        downtime_risk=DowntimeRisk.LOW,
        reversible=False,
        prerequisites=[
            "Ask its owner, and check how long this data must be kept (contracts, accounting).",
            "Export it first: az sql db export (needs an administrator and a storage account). "
            "Azure can restore a deleted database for a few days only, while its server exists.",
        ],
        docs_url=f"{_DOCS}/azure-sql/database/recovery-using-backups",
    )


def unused_redis(cache: dict[str, Any], subscription: str) -> FixGuidance:
    name = str(cache["name"])
    return FixGuidance(
        summary_en=f"Delete the Redis cache {name}, empty and unused.",
        summary_fr=f"Supprimer le cache Redis {name}, vide et inutilisé.",
        why_en="It held no key and answered no request in 30 days. It is billed by the hour.",
        why_fr=(
            "Il n'a contenu aucune clé et répondu à aucune requête en 30 jours. "
            "Il est facturé à l'heure."
        ),
        cli=f"az redis delete {_where(cache, subscription)} --yes",
        iac=_remove("azurerm_redis_cache", "Microsoft.Cache/redis", name),
        downtime_risk=DowntimeRisk.LOW,
        reversible=False,
        prerequisites=[
            "Check that no application uses it to pass messages (publish/subscribe) or waits for "
            "it at start-up. There is nothing to back up: the cache is empty."
        ],
        docs_url=f"{_DOCS}/azure-cache-for-redis/cache-overview",
    )


def oversized_cosmos(
    container: dict[str, Any],
    account: str,
    database: str,
    subscription: str,
    current: int,
    new: int,
    peak: float,
) -> FixGuidance:
    name = str(container["name"])
    return FixGuidance(
        summary_en=f"Lower the throughput of container {name} from {current} to {new} RU/s.",
        summary_fr=f"Baisser le débit du conteneur {name} de {current} à {new} RU/s.",
        why_en=(
            f"Over 30 days, it never used more than {peak:g} % of the throughput you pay for "
            "every hour."
        ),
        why_fr=(
            f"Sur 30 jours, il n'a jamais utilisé plus de {peak:g} % du débit que vous payez à "
            "chaque heure."
        ),
        cli=(
            f"az cosmosdb sql container throughput update --account-name {q(account)} "
            f"--database-name {q(database)} --name {q(name)} "
            f"--resource-group {q(resource_group(container['id']))} "
            f"--subscription {q(subscription)} --throughput {new}"
        ),
        iac=iac(
            f"# In azurerm_cosmosdb_sql_container\nthroughput = {new}",
            "// In Microsoft.DocumentDB/databaseAccounts/sqlDatabases/containers\n"
            f"properties: {{\n  options: {{\n    throughput: {new}\n  }}\n}}",
        ),
        downtime_risk=DowntimeRisk.LOW,
        reversible=True,
        prerequisites=[
            "Check that no yearly peak is coming (sales, closing). Too low, requests are refused "
            "with the code 429 until you raise it again.",
            "With reserved capacity, the saving only comes once the reservation covers less.",
        ],
        docs_url=f"{_DOCS}/cosmos-db/set-throughput",
    )
