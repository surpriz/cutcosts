"""Check the exclusions of the Azure role against the operations Azure really has.

Azure refuses the whole role when one name is unknown, and its documentation
lists names that do not exist. So this reads the live list, from any signed-in
Azure CLI session (read-only, nothing about the subscription):

    U="https://management.azure.com/providers/Microsoft.Authorization/providerOperations"
    az rest --method get --url "$U?api-version=2022-04-01&\\$expand=resourceTypes" > ops.json
    cd backend && python scripts/check_azure_role_exclusions.py ops.json

Exits with 1 when a name is unknown. Also lists the reads still allowed whose
name hints at a key or at content: a person decides, many are harmless.
"""

import json
import re
import sys
from pathlib import Path
from typing import Any

TEMPLATE = Path(__file__).resolve().parents[1] / "app/assets/azure/cutcosts-readonly-role.json"
SUSPECT = re.compile(
    r"secret|password|credential|sharedkey|accesskey|apikey|listkey|/keys/|token"
    r"|connectionstring|appsettings|publishxml|/contents?/|/output/|/streams?/|/logs?/|logfiles"
    r"|/query|querytext|/pull/|hostruntime|namedvalues|/variables/",
    re.IGNORECASE,
)


def control_reads(catalogue: dict[str, Any]) -> set[str]:
    """Every control plane read. Data actions are never granted by the role."""
    operations = [
        operation
        for provider in catalogue["value"]
        for source in (provider, *(provider.get("resourceTypes") or []))
        for operation in source.get("operations") or []
    ]
    return {
        operation["name"]
        for operation in operations
        if not operation.get("isDataAction") and operation["name"].lower().endswith("/read")
    }


def check(exclusions: list[str], reads: set[str]) -> tuple[list[str], list[str]]:
    """Exclusions unknown to Azure, then suspect reads still allowed."""
    patterns = [
        re.compile(re.escape(name).replace(r"\*", ".+") + "$", re.IGNORECASE) for name in exclusions
    ]
    unknown = [
        name
        for name, pattern in zip(exclusions, patterns, strict=True)
        if not any(pattern.match(read) for read in reads)
    ]
    allowed = [read for read in reads if not any(pattern.match(read) for pattern in patterns)]
    return unknown, sorted(read for read in allowed if SUSPECT.search(read))


if __name__ == "__main__":
    role = json.loads(TEMPLATE.read_text(encoding="utf-8"))["resources"][0]["properties"]
    found_reads = control_reads(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    bad, suspects = check(role["permissions"][0]["notActions"], found_reads)
    print("\n".join(["Suspect reads still allowed:", *suspects]))
    print(f"\n{len(found_reads)} reads in Azure, {len(bad)} unknown exclusion(s)", *bad, sep="\n")
    sys.exit(1 if bad else 0)
