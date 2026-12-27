"""Generate the permission list shown to customers from the Azure role template.

The onboarding transparency screen and the public /security page both read the
generated JSON, so neither can list something the deployed role does not do.

    cd backend && python scripts/sync_azure_role_permissions.py

Run it after every change to app/assets/azure/cutcosts-readonly-role.json. A
test fails when the committed file is out of date.
"""

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "backend" / "app" / "assets" / "azure" / "cutcosts-readonly-role.json"
OUTPUT = ROOT / "frontend" / "src" / "lib" / "security" / "azure-role-permissions.json"


def build(template: str) -> dict[str, Any]:
    resources = json.loads(template)["resources"]
    (role,) = (r for r in resources if r["type"] == "Microsoft.Authorization/roleDefinitions")
    (permission,) = role["properties"]["permissions"]
    return {
        "_comment": (
            "Generated from backend/app/assets/azure/cutcosts-readonly-role.json by "
            "backend/scripts/sync_azure_role_permissions.py. Do not edit by hand."
        ),
        "actions": permission["actions"],
        "notActions": permission["notActions"],
        "dataActions": permission["dataActions"],
    }


def render() -> str:
    return json.dumps(build(TEMPLATE.read_text(encoding="utf-8")), indent=2) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}")
