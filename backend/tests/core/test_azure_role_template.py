"""Guards on the Azure role template (rules 7.1, 7.4, 7.6)."""

import json
import re

from app.providers.azure_session import CONNECTION_LABEL, ROLE_TEMPLATE, filled_template, role_id
from scripts.check_azure_role_exclusions import check, control_reads
from scripts.sync_azure_role_permissions import OUTPUT, TEMPLATE, render

DOCUMENT = json.loads(TEMPLATE.read_text(encoding="utf-8"))
ROLE, ASSIGNMENT = (resource["properties"] for resource in DOCUMENT["resources"])
(PERMISSION,) = ROLE["permissions"]


def excluded(operation: str) -> bool:
    patterns = (re.escape(p).replace(r"\*", ".+") for p in PERMISSION["notActions"])
    return any(re.fullmatch(p, operation, re.IGNORECASE) for p in patterns)


def test_backend_and_generator_use_the_same_file() -> None:
    assert ROLE_TEMPLATE == TEMPLATE


def test_only_reads_and_no_data_action() -> None:
    assert PERMISSION["actions"] == ["*/read"]
    assert PERMISSION["dataActions"] == []


def test_exclusions_are_valid_and_unique() -> None:
    names = [name.lower() for name in PERMISSION["notActions"]]
    assert len(set(names)) == len(names)
    assert all(name.endswith("/read") for name in names)
    assert all(name.count("*") <= 1 for name in names)  # Azure allows one wildcard


def test_the_live_check_finds_unknown_names_and_forgotten_keys() -> None:
    names = ("A/x/read", "A/x/apiKeys/read", "A/y/read", "A/x/write")
    catalogue = {
        "value": [
            {
                "operations": [{"name": "A/data/read", "isDataAction": True}],
                "resourceTypes": [{"operations": [{"name": name} for name in names]}],
            }
        ]
    }
    reads = control_reads(catalogue)
    assert reads == {"A/x/read", "A/x/apiKeys/read", "A/y/read"}
    assert check(["A/Y/read", "A/gone/read", "A/gone/*/read"], reads) == (
        ["A/gone/read", "A/gone/*/read"],
        ["A/x/apiKeys/read"],
    )


def test_content_and_keys_are_excluded() -> None:
    for operation in (
        "Microsoft.OperationalInsights/workspaces/query/read",
        "Microsoft.OperationalInsights/workspaces/query/SigninLogs/read",
        "Microsoft.OperationalInsights/workspaces/sharedKeys/read",
        "Microsoft.OperationalInsights/workspaces/listKeys/read",
        "Microsoft.Insights/logs/SecurityEvent/read",
        "Microsoft.Insights/components/query/read",
        "Microsoft.ContainerInstance/containerGroups/containers/logs/read",
        "Microsoft.ContainerRegistry/registries/pull/read",
        "Microsoft.Web/sites/config/web/connectionstrings/read",
        "Microsoft.Web/sites/hostruntime/functions/keys/read",
        "Microsoft.Network/connections/sharedKey/read",
        "Microsoft.Automation/automationAccounts/runbooks/content/read",
        "Microsoft.Resources/deployments/read",
        "Microsoft.Resources/subscriptions/resourcegroups/deployments/read",
    ):
        assert excluded(operation), operation


def test_what_the_connection_and_the_scan_need_is_not_excluded() -> None:
    for operation in (
        "Microsoft.Authorization/roleAssignments/read",
        "Microsoft.Resources/subscriptions/read",
        "Microsoft.Compute/virtualMachines/read",
        "Microsoft.Insights/metrics/read",
        "Microsoft.Security/assessments/read",
        "Microsoft.CostManagement/query/read",
    ):
        assert not excluded(operation), operation


def test_assigns_only_the_custom_role_and_carries_the_code() -> None:
    assert len(DOCUMENT["resources"]) == 2
    assert "parameters('roleId')" in ASSIGNMENT["roleDefinitionId"]
    assert ASSIGNMENT["principalType"] == "ServicePrincipal"
    assert ASSIGNMENT["description"].startswith(f"[format('{CONNECTION_LABEL}")
    assert "parameters('connectionCode')" in ASSIGNMENT["description"]


def test_filling_a_template_does_not_leak_into_the_next_one() -> None:
    first = filled_template("p1", "code-1")
    second = filled_template("p2", "code-2")
    assert first["parameters"]["roleId"]["defaultValue"] == role_id("code-1")
    assert second["parameters"]["connectionCode"]["defaultValue"] == "code-2"
    assert "defaultValue" not in json.loads(TEMPLATE.read_text())["parameters"]["principalId"]


def test_permission_list_is_generated_from_the_template() -> None:
    assert (
        OUTPUT.read_text(encoding="utf-8") == render()
    ), "Run: cd backend && python scripts/sync_azure_role_permissions.py"
