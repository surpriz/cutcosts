"""Guards on the CloudFormation role template (rules 7.1, 7.2, 7.4, 7.6)."""

from pathlib import Path

import yaml

from scripts.sync_aws_role_permissions import OUTPUT, build, render

TEMPLATE = Path(__file__).resolve().parents[3] / "infra" / "aws" / "cutcosts-readonly-role.yaml"


class _CfnLoader(yaml.SafeLoader):
    pass


def _tag(loader, suffix, node):  # !Ref, !Sub, !GetAtt...
    if isinstance(node, yaml.ScalarNode):
        return {suffix: loader.construct_scalar(node)}
    return {suffix: loader.construct_sequence(node)}


_CfnLoader.add_multi_constructor("!", _tag)


def _role() -> dict:
    document = yaml.load(TEMPLATE.read_text(), Loader=_CfnLoader)  # noqa: S506 - safe loader subclass
    return document["Resources"]["CutCostsReadOnlyRole"]["Properties"]


def _statements(effect: str) -> list[dict]:
    return [
        statement
        for policy in _role()["Policies"]
        for statement in policy["PolicyDocument"]["Statement"]
        if statement["Effect"] == effect
    ]


def test_trust_requires_the_external_id() -> None:
    (statement,) = _role()["AssumeRolePolicyDocument"]["Statement"]
    assert statement["Action"] == "sts:AssumeRole"
    assert statement["Condition"]["StringEquals"]["sts:ExternalId"] == {"Ref": "ExternalId"}


def test_managed_policies_are_view_only_and_security_audit_never_read_only() -> None:
    arns = " ".join(str(arn) for arn in _role()["ManagedPolicyArns"])
    assert "job-function/ViewOnlyAccess" in arns
    assert "SecurityAudit" in arns
    assert "ReadOnlyAccess" not in arns.replace("ViewOnlyAccess", "")


def test_no_write_and_no_content_read_is_allowed() -> None:
    allowed = [action for s in _statements("Allow") for action in s["Action"]]
    forbidden_prefixes = ("s3:Get", "lambda:GetFunction", "dynamodb:GetItem", "secretsmanager:Get")
    assert not [a for a in allowed if a.startswith(forbidden_prefixes) or "*" in a]
    write_verbs = ("Put", "Create", "Delete", "Update", "Modify", "Terminate", "Stop", "Start")
    assert not [a for a in allowed if a.split(":")[1].startswith(write_verbs)]


def test_content_reads_are_explicitly_denied() -> None:
    denied = {action for s in _statements("Deny") for action in s["Action"]}
    for action in ("s3:GetObject", "lambda:GetFunction", "secretsmanager:GetSecretValue",
                   "rds:DownloadDBLogFilePortion", "cloudformation:GetTemplate",
                   "cloudformation:DescribeStacks", "glue:GetConnection", "glue:GetConnections",
                   "ssm:GetDocument"):
        assert action in denied


def test_side_effects_we_never_need_are_denied() -> None:
    """Classed Read/List by AWS but they trigger something: denied by least privilege."""
    denied = {action for s in _statements("Deny") for action in s["Action"]}
    for action in ("config:DeliverConfigSnapshot", "aws-external-anthropic:CallWithBearerToken",
                   "bedrock-mantle:CallWithBearerToken"):
        assert action in denied


def test_permission_list_is_generated_from_the_template() -> None:
    """The onboarding screen and /security read this file: it must be up to date."""
    assert OUTPUT.read_text(encoding="utf-8") == render(), (
        "Run: cd backend && python scripts/sync_aws_role_permissions.py"
    )


def test_generated_list_covers_every_statement() -> None:
    generated = build(TEMPLATE.read_text())
    assert generated["managedPolicies"] == ["ViewOnlyAccess", "SecurityAudit"]
    assert generated["allow"] == [a for s in _statements("Allow") for a in s["Action"]]
    assert generated["deny"] == [a for s in _statements("Deny") for a in s["Action"]]


def test_decrypting_is_refused_except_for_lambda_variables() -> None:
    """A blanket deny made AWS-12 fail for every customer."""
    (statement,) = [s for s in _statements("Deny") if "kms:Decrypt" in s["Action"]]
    assert statement["Action"] == ["kms:Decrypt"]
    assert statement["Condition"] == {
        "StringNotLike": {"kms:ViaService": "lambda.*.amazonaws.com"}
    }
    # Never granted here: only the policy of the AWS-managed key opens it.
    assert not [a for s in _statements("Allow") for a in s["Action"] if a.startswith("kms:")]
