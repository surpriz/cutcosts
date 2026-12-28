"""AZ-01 to AZ-13: what is reported, and what must not be."""

import json
import socket
from datetime import UTC, datetime
from typing import Any

import pytest

from app.checks.azure.access import (
    OWNER,
    USER_ACCESS_ADMINISTRATOR,
    ApplicationOwner,
    TooManyOwners,
)
from app.checks.azure.dangling_dns import DanglingDnsRecord, name_exists
from app.checks.azure.databases import MissingEncryption, OpenDatabaseServer
from app.checks.azure.disk_exports import DiskExportLink
from app.checks.azure.monitoring import ActivityLogNotExported, DefenderDisabled
from app.checks.azure.network import OpenDatabasePort, OpenRemoteAdmin
from app.checks.azure.secrets import ContainerPlaintextSecret
from app.checks.azure.storage import OldStorageKey, PublicBlobContainer
from app.checks.engine.base import CheckFailedError
from app.domain.enums import Severity
from tests.checks.azure_fakes import SCOPE, SUBSCRIPTION, FakeAzure, error, resource

NOW = datetime(2028, 1, 10, tzinfo=UTC)
STORAGE = "Microsoft.Storage/storageAccounts"
NSG = "Microsoft.Network/networkSecurityGroups"


# --- AZ-01, AZ-08: storage ---------------------------------------------------


def _storage(containers: Any, **settings: Any) -> FakeAzure:
    account = resource(STORAGE, "acmedata", **settings)
    azure = FakeAzure().provide(STORAGE, [account])
    return azure.on(f"{account['id']}/blobServices/default/containers", containers)


def _container(name: str, access: str) -> dict[str, Any]:
    return {"name": name, "properties": {"publicAccess": access}}


async def test_az01_reports_only_the_public_containers() -> None:
    azure = _storage([_container("site", "Blob"), _container("private", "None")])
    [draft] = await PublicBlobContainer().run(azure.context())
    assert draft.evidence["public_containers"] == {"site": "Blob"}
    assert draft.resource.resource_id == draft.resource.resource_id.lower()
    assert "--allow-blob-public-access false" in draft.fix_guidance.cli


@pytest.mark.parametrize(
    "settings",
    [
        {"allowBlobPublicAccess": False},
        {"publicNetworkAccess": "Disabled"},
        {"networkAcls": {"defaultAction": "Deny"}},
    ],
)
async def test_az01_closed_account_is_clean(settings: dict[str, Any]) -> None:
    azure = _storage([_container("site", "Blob")], **settings)
    assert await PublicBlobContainer().run(azure.context()) == []


async def test_az01_private_containers_or_no_blob_service_are_clean() -> None:
    assert await PublicBlobContainer().run(_storage([_container("a", "None")]).context()) == []
    files_only = _storage(error(400, "FeatureNotSupportedForAccount"))
    assert await PublicBlobContainer().run(files_only.context()) == []


async def test_az08_old_key_and_never_renewed_key() -> None:
    dates = {"key1": "2027-01-01T00:00:00.1234567Z", "key2": "2028-01-01T00:00:00Z"}
    azure = _storage([], keyCreationTime=dates)
    [draft] = await OldStorageKey(lambda: NOW).run(azure.context())
    assert list(draft.evidence["key_age_days"]) == ["key1"]
    assert "--key primary" in draft.fix_guidance.cli and "secondary" not in draft.fix_guidance.cli

    never = _storage([], keyCreationTime={"key1": None}, creationTime="2020-01-01T00:00:00Z")
    [draft] = await OldStorageKey(lambda: NOW).run(never.context())
    assert set(draft.evidence["key_age_days"]) == {"key1", "key2"}


async def test_az08_recent_or_disabled_keys_are_clean() -> None:
    recent = {"key1": "2027-12-01T00:00:00Z", "key2": "2027-12-01T00:00:00Z"}
    old = {"key1": "2020-01-01T00:00:00Z", "key2": "2020-01-01T00:00:00Z"}
    for settings in (
        {"keyCreationTime": recent},
        {"keyCreationTime": old, "allowSharedKeyAccess": False},
    ):
        assert await OldStorageKey(lambda: NOW).run(_storage([], **settings).context()) == []


# --- AZ-02: export links -----------------------------------------------------


async def test_az02_disk_and_snapshot_with_a_link() -> None:
    disks = [
        resource("Microsoft.Compute/disks", "open", diskState="ActiveSAS"),
        resource("Microsoft.Compute/disks", "fine", diskState="Attached"),
    ]
    snapshots = [
        resource("Microsoft.Compute/snapshots", "copy", diskState="ActiveSAS"),
        resource("Microsoft.Compute/snapshots", "quiet", diskState="Unattached"),
    ]
    azure = FakeAzure().provide("Microsoft.Compute/disks", disks)
    azure.provide("Microsoft.Compute/snapshots", snapshots)
    drafts = await DiskExportLink().run(azure.context())
    assert [d.resource.name for d in drafts] == ["open", "copy"]
    assert "az snapshot revoke-access" in drafts[1].fix_guidance.cli


# --- AZ-03, AZ-04: network ---------------------------------------------------


def _rule(name: str, priority: int, access: str = "Allow", **values: Any) -> dict[str, Any]:
    defaults = {
        "direction": "Inbound",
        "protocol": "Tcp",
        "sourceAddressPrefix": "*",
        "destinationAddressPrefix": "*",
        "destinationPortRange": "22",
    }
    return {
        "name": name,
        "properties": {**defaults, "priority": priority, "access": access, **values},
    }


def _group(*rules: dict[str, Any], attached: bool = True) -> FakeAzure:
    links = {"subnets": [{"id": "/subnet"}]} if attached else {}
    return FakeAzure().provide(NSG, [resource(NSG, "web", securityRules=list(rules), **links)])


@pytest.mark.parametrize(
    "values",
    [
        {},
        {"sourceAddressPrefix": "Internet", "protocol": "*", "destinationPortRange": "*"},
        {"sourceAddressPrefix": "0.0.0.0/0", "destinationPortRange": "20-30"},
        {
            "sourceAddressPrefix": None,
            "sourceAddressPrefixes": ["10.0.0.0/8", "0.0.0.0/0"],
            "destinationPortRange": None,
            "destinationPortRanges": ["443", "22"],
        },
    ],
)
async def test_az03_ssh_open_to_the_internet(values: dict[str, Any]) -> None:
    [draft] = await OpenRemoteAdmin().run(_group(_rule("ssh", 100, **values)).context())
    assert "22" in draft.evidence["exposed_ports"]
    assert draft.severity is None  # the default, high
    assert "--name ssh" in draft.fix_guidance.cli


@pytest.mark.parametrize(
    "rules",
    [
        [_rule("deny", 100, "Deny"), _rule("ssh", 200)],
        [_rule("office", 100, sourceAddressPrefix="203.0.113.0/24")],
        [_rule("udp", 100, protocol="Udp")],
        [_rule("out", 100, direction="Outbound")],
        [_rule("web", 100, destinationPortRange="443")],
        [],
    ],
    ids=["denied-first", "office-only", "udp", "outbound", "other-port", "no-rule"],
)
async def test_az03_closed_group_is_clean(rules: list[dict[str, Any]]) -> None:
    assert await OpenRemoteAdmin().run(_group(*rules).context()) == []


async def test_az03_later_or_partial_deny_does_not_close_the_port() -> None:
    late = _group(_rule("ssh", 100), _rule("deny", 200, "Deny"))
    partial = _group(
        _rule("deny-one", 100, "Deny", destinationAddressPrefix="10.0.0.4"), _rule("ssh", 200)
    )
    for azure in (late, partial):
        assert len(await OpenRemoteAdmin().run(azure.context())) == 1


async def test_az04_database_port_and_unused_group() -> None:
    rule = _rule("pg", 100, destinationPortRange="5432")
    [draft] = await OpenDatabasePort().run(_group(rule).context())
    assert draft.evidence["exposed_ports"] == {"5432": "PostgreSQL"}
    [unused] = await OpenDatabasePort().run(_group(rule, attached=False).context())
    assert unused.severity is Severity.LOW
    assert await OpenDatabasePort().run(_group(_rule("ssh", 100)).context()) == []


# --- AZ-05, AZ-11: databases -------------------------------------------------

SQL, PG, MY = (
    "Microsoft.Sql/servers",
    "Microsoft.DBforPostgreSQL/flexibleServers",
    "Microsoft.DBforMySQL/flexibleServers",
)


def _databases(**servers: list[dict[str, Any]]) -> FakeAzure:
    azure = FakeAzure()
    for name, path in (("sql", SQL), ("pg", PG), ("my", MY)):
        azure.provide(path, servers.get(name, []))
    return azure


def _firewall(name: str, start: str, end: str) -> dict[str, Any]:
    return {"name": name, "properties": {"startIpAddress": start, "endIpAddress": end}}


async def test_az05_open_firewalls_including_a_split_range() -> None:
    sql, pg = resource(SQL, "sql1", publicNetworkAccess="Enabled"), resource(PG, "pg1")
    azure = _databases(sql=[sql], pg=[pg])
    azure.on(f"{sql['id']}/firewallRules", [_firewall("all", "0.0.0.0", "255.255.255.255")])
    halves = [
        _firewall("low", "0.0.0.0", "127.255.255.255"),
        _firewall("high", "128.0.0.0", "255.255.255.255"),
    ]
    azure.on(f"{pg['id']}/firewallRules", halves)
    drafts = await OpenDatabaseServer().run(azure.context())
    assert [d.resource.name for d in drafts] == ["sql1", "pg1"]
    assert "az sql server firewall-rule delete" in drafts[0].fix_guidance.cli
    assert drafts[1].fix_guidance.cli.count("--rule-name") == 2


async def test_az05_office_azure_services_or_private_server_are_clean() -> None:
    office = resource(SQL, "sql1", publicNetworkAccess="Enabled")
    private = resource(MY, "my1", network={"publicNetworkAccess": "Disabled"})
    azure = _databases(sql=[office], my=[private])
    rules = [
        _firewall("office", "203.0.113.1", "203.0.113.9"),
        _firewall("AllowAllWindowsAzureIps", "0.0.0.0", "0.0.0.0"),
    ]
    azure.on(f"{office['id']}/firewallRules", rules)
    assert await OpenDatabaseServer().run(azure.context()) == []


def _encryption(tde: str, tls: str, https_only: bool) -> FakeAzure:
    sql, pg = resource(SQL, "sql1"), resource(PG, "pg1")
    azure = _databases(sql=[sql], pg=[pg])
    base = f"{sql['id']}/databases"
    databases = [
        {"id": f"{base}/{name}", "name": name, "location": "westeurope"}
        for name in ("master", "shop")
    ]
    azure.on(base, databases)
    azure.on(f"{base}/shop/transparentDataEncryption", [{"properties": {"state": tde}}])
    azure.on(f"{pg['id']}/configurations/require_secure_transport", {"properties": {"value": tls}})
    return azure.provide(
        STORAGE, [resource(STORAGE, "acmedata", supportsHttpsTrafficOnly=https_only)]
    )


async def test_az11_every_kind_of_missing_encryption() -> None:
    drafts = await MissingEncryption().run(_encryption("Disabled", "off", False).context())
    assert {d.resource.resource_type for d in drafts} == {
        "storage_account",
        "sql_database",
        "postgresql_server",
    }


async def test_az11_encrypted_is_clean() -> None:
    assert await MissingEncryption().run(_encryption("Enabled", "ON", True).context()) == []


async def test_az11_a_refused_service_keeps_what_the_others_show() -> None:
    azure = _encryption("Disabled", "off", False).provide(SQL, error(403, "AuthorizationFailed"))
    with pytest.raises(CheckFailedError) as raised:
        await MissingEncryption().run(azure.context())
    assert raised.value.code == "AuthorizationFailed"
    assert len(raised.value.partial) == 2


# --- AZ-06, AZ-07: privileged access ----------------------------------------


def _roles(*given: tuple[str, str, str], **extra: Any) -> FakeAzure:
    items = [
        {
            "id": f"{SCOPE}/providers/Microsoft.Authorization/roleAssignments/a{n}",
            "properties": {
                "principalId": principal,
                "principalType": kind,
                "roleDefinitionId": f"{SCOPE}/roleDefinitions/{role}",
                "scope": SCOPE,
                **extra,
            },
        }
        for n, (principal, kind, role) in enumerate(given)
    ]
    return FakeAzure().provide("Microsoft.Authorization/roleAssignments", items)


async def test_az06_counts_distinct_people_and_groups() -> None:
    four = [("u1", "User", OWNER), ("u2", "User", OWNER), ("g1", "Group", OWNER)]
    [draft] = await TooManyOwners().run(_roles(*four, ("u4", "User", OWNER)).context())
    assert (draft.evidence["owner_count"], draft.evidence["groups"]) == (4, 1)
    assert draft.resource.resource_type == "account"

    clean = _roles(*four, ("u1", "User", OWNER), ("app", "ServicePrincipal", OWNER))
    assert await TooManyOwners().run(clean.context()) == []


async def test_az07_application_with_full_control() -> None:
    azure = _roles(("app", "ServicePrincipal", OWNER), ("u1", "User", OWNER))
    [draft] = await ApplicationOwner().run(azure.context())
    assert draft.evidence["application_object_id"] == "app"
    assert draft.fix_guidance.cli.endswith("/roleAssignments/a0")


async def test_az07_limited_applications_are_clean() -> None:
    reader = _roles(("app", "ServicePrincipal", "acdd72a7-3385-48ef-bd42-f606fba81ae7"))
    limited = _roles(("app", "ServicePrincipal", USER_ACCESS_ADMINISTRATOR), condition="only X")
    for azure in (reader, limited):
        assert await ApplicationOwner().run(azure.context()) == []


# --- AZ-09, AZ-10: traces and detection -------------------------------------


def _export(enabled: bool, **destination: str) -> dict[str, Any]:
    logs = [{"category": "Administrative", "enabled": enabled}]
    return {"name": "export", "properties": {"logs": logs, **destination}}


async def test_az09_activity_log_export() -> None:
    path = "Microsoft.Insights/diagnosticSettings"
    for settings in ([], [_export(False, workspaceId="/ws")], [_export(True)]):
        [draft] = await ActivityLogNotExported().run(FakeAzure().provide(path, settings).context())
        assert SUBSCRIPTION in draft.fix_guidance.cli
    exported = FakeAzure().provide(path, [_export(True, storageAccountId="/sa")])
    assert await ActivityLogNotExported().run(exported.context()) == []


def _defender(resources: list[str], plans: Any) -> FakeAzure:
    azure = FakeAzure().on(f"{SCOPE}/resources", [{"type": kind} for kind in resources])
    return azure.provide("Microsoft.Security/pricings", plans)


def _plan(name: str, tier: str) -> dict[str, Any]:
    return {"name": name, "properties": {"pricingTier": tier}}


async def test_az10_reports_only_plans_of_services_in_use() -> None:
    plans = [_plan("VirtualMachines", "Free"), _plan("KeyVaults", "Free")]
    azure = _defender(["Microsoft.Compute/virtualMachines"] * 2, plans)
    [draft] = await DefenderDisabled().run(azure.context())
    assert draft.evidence["plans_off"] == {"VirtualMachines": {"resources": 2}}
    assert "paid" in draft.fix_guidance.why_en and "payant" in draft.fix_guidance.why_fr


async def test_az10_never_opened_enabled_or_nothing_to_watch() -> None:
    machine = ["Microsoft.Compute/virtualMachines"]
    never = _defender(machine, error(409, "MissingSubscriptionRegistration"))
    assert len(await DefenderDisabled().run(never.context())) == 1
    enabled = _defender(machine, [_plan("VirtualMachines", "Standard")])
    assert await DefenderDisabled().run(enabled.context()) == []
    assert await DefenderDisabled().run(_defender([], []).context()) == []


# --- AZ-12: secrets ----------------------------------------------------------

SECRET = "hunter2-very-secret-value"
APPS, JOBS, ACI = (
    "Microsoft.App/containerApps",
    "Microsoft.App/jobs",
    "Microsoft.ContainerInstance/containerGroups",
)


def _containers(app_env: list[dict[str, Any]], group_env: list[dict[str, Any]]) -> FakeAzure:
    app = resource(APPS, "api", template={"containers": [{"env": app_env}]})
    group = resource(ACI, "batch", containers=[{"properties": {"environmentVariables": group_env}}])
    return FakeAzure().provide(APPS, [app]).provide(JOBS, []).provide(ACI, [group])


async def test_az12_finds_secrets_and_never_keeps_the_value() -> None:
    key = "DefaultEndpointsProtocol=https;AccountName=x;AccountKey=" + "A" * 86 + "=="
    azure = _containers(
        [{"name": "DB_PASSWORD", "value": SECRET}], [{"name": "STORAGE", "value": key}]
    )
    context = azure.context()
    drafts = await ContainerPlaintextSecret().run(context)
    assert [d.evidence["variables"] for d in drafts] == [
        [{"name": "DB_PASSWORD", "pattern": "name:password"}],
        [{"name": "STORAGE", "pattern": "azure_account_key"}],
    ]
    stored = repr(drafts) + repr(context.shared)
    assert SECRET not in stored and "A" * 40 not in stored
    assert "DB_PASSWORD=secretref:db-password" in drafts[0].fix_guidance.cli


async def test_az12_references_and_plain_settings_are_clean() -> None:
    azure = _containers(
        [
            {"name": "DB_PASSWORD", "secretRef": "db-password"},
            {"name": "LOG_LEVEL", "value": "debug"},
            {"name": "API_SECRET", "value": "https://acme.vault.azure.net/secrets/api"},
        ],
        [{"name": "DB_PASSWORD", "secureValue": None}],
    )
    assert await ContainerPlaintextSecret().run(azure.context()) == []


# --- AZ-13: DNS --------------------------------------------------------------


def _dns(target: str, zone_type: str = "Public", ips: Any = ()) -> FakeAzure:
    zone = resource("Microsoft.Network/dnsZones", "acme.fr", zoneType=zone_type)
    record = {
        "id": f"{zone['id']}/CNAME/shop",
        "name": "shop",
        "properties": {"TTL": 300, "CNAMERecord": {"cname": target}},
    }
    azure = FakeAzure().provide("Microsoft.Network/dnsZones", [zone])
    azure.on(f"{zone['id']}/CNAME", [record])
    return azure.provide("Microsoft.Network/publicIPAddresses", list(ips)).provide(ACI, [])


async def _gone(_name: str) -> bool:
    return False


async def _alive(_name: str) -> bool:
    return True


async def test_az13_target_that_no_longer_exists() -> None:
    azure = _dns("acme-shop.azurewebsites.net.")
    [draft] = await DanglingDnsRecord(_gone).run(azure.context())
    assert draft.resource.name == "shop.acme.fr"
    assert draft.evidence["target"] == "acme-shop.azurewebsites.net"


async def test_az13_living_foreign_private_or_owned_targets_are_clean() -> None:
    live = _dns("acme-shop.azurewebsites.net")
    assert await DanglingDnsRecord(_alive).run(live.context()) == []
    name = "vm1.westeurope.cloudapp.azure.com"
    owned = [resource("Microsoft.Network/publicIPAddresses", "ip", dnsSettings={"fqdn": name})]
    for azure in (
        _dns("shops.example.com"),
        _dns("a.trafficmanager.net", "Private"),
        _dns(name, ips=owned),
    ):
        assert await DanglingDnsRecord(_gone).run(azure.context()) == []


async def test_az13_a_dns_failure_is_not_a_missing_target(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(*_args: Any, **_kwargs: Any) -> Any:
        raise socket.gaierror(socket.EAI_AGAIN, "try again")

    monkeypatch.setattr(socket, "getaddrinfo", unavailable)
    with pytest.raises(CheckFailedError, match="DnsLookupFailed"):
        await DanglingDnsRecord(name_exists).run(_dns("a.azurewebsites.net").context())


# --- shared ------------------------------------------------------------------


async def test_customer_names_cannot_change_the_command_or_the_snippet() -> None:
    nasty = "x; rm -rf / #\n'}"
    rule = _rule(nasty, 100)
    [draft] = await OpenRemoteAdmin().run(_group(rule).context())
    assert "--name 'x; rm -rf / #\n'\"'\"'}'" in draft.fix_guidance.cli
    assert (
        draft.fix_guidance.iac.bicep and "\n'}" not in draft.fix_guidance.iac.bicep.split("//")[1]
    )


async def test_resource_groups_to_scan_are_respected() -> None:
    disks = [
        resource("Microsoft.Compute/disks", "in", diskState="ActiveSAS"),
        resource("Microsoft.Compute/disks", "out", group="other", diskState="ActiveSAS"),
    ]
    azure = FakeAzure().provide("Microsoft.Compute/disks", disks)
    azure.provide("Microsoft.Compute/snapshots", [])
    drafts = await DiskExportLink().run(azure.context(resource_groups=("RG-App",)))
    assert [d.resource.name for d in drafts] == ["in"]
    assert json.dumps(drafts[0].evidence)
