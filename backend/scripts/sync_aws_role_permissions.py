"""Generate the permission list shown to customers from the AWS role template.

The onboarding transparency screen and the public /security page both read the
generated JSON, so neither can list something the deployed role does not do.

    cd backend && python scripts/sync_aws_role_permissions.py

Run it after every change to infra/aws/cutcosts-readonly-role.yaml. A test
fails when the committed file is out of date.
"""

import json
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "infra" / "aws" / "cutcosts-readonly-role.yaml"
OUTPUT = ROOT / "frontend" / "src" / "lib" / "security" / "aws-role-permissions.json"


class _CfnLoader(yaml.SafeLoader):
    """Safe YAML loader that also understands !Ref, !Sub, !GetAtt..."""


def _tag(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> dict[str, Any]:
    if isinstance(node, yaml.ScalarNode):
        return {suffix: loader.construct_scalar(node)}
    return {suffix: loader.construct_sequence(node)}


_CfnLoader.add_multi_constructor("!", _tag)


def build(template: str) -> dict[str, Any]:
    document = yaml.load(template, Loader=_CfnLoader)  # noqa: S506 - safe loader subclass
    role = document["Resources"]["CutCostsReadOnlyRole"]["Properties"]
    actions: dict[str, list[str]] = {"Allow": [], "Deny": []}
    for policy in role["Policies"]:
        for statement in policy["PolicyDocument"]["Statement"]:
            actions[statement["Effect"]].extend(statement["Action"])
    return {
        "_comment": (
            "Generated from infra/aws/cutcosts-readonly-role.yaml by "
            "backend/scripts/sync_aws_role_permissions.py. Do not edit by hand."
        ),
        "managedPolicies": [
            str(arn["Sub"]).rsplit("/", 1)[-1] for arn in role["ManagedPolicyArns"]
        ],
        "allow": actions["Allow"],
        "deny": actions["Deny"],
    }


def render() -> str:
    return json.dumps(build(TEMPLATE.read_text(encoding="utf-8")), indent=2) + "\n"


if __name__ == "__main__":
    OUTPUT.write_text(render(), encoding="utf-8")
    print(f"Wrote {OUTPUT.relative_to(ROOT)}")
