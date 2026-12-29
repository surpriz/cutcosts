"""What the CutCosts connection role grants, for the controls' own check.

The role is defined in ``infra/aws/cutcosts-readonly-role.yaml``, the single
source of what /security shows. A test checks every ``required_actions`` of
every control against the managed policies below and the template itself.

The role is ``ViewOnlyAccess`` + ``SecurityAudit`` + explicit billing, metrics
and pricing reads (decision 35). Below: the managed-policy entries the native
controls rely on, read on the AWS managed policy reference pages
(SecurityAudit v96, ViewOnlyAccess v50, both edited 2026-12-09).

Re-read the two pages when AWS publishes a new version of either policy.
"""

import fnmatch

MANAGED_POLICIES = {
    "arn:aws:iam::aws:policy/SecurityAudit": "v96",
    "arn:aws:iam::aws:policy/job-function/ViewOnlyAccess": "v50",
}

# Entries quoted from the managed policies (wildcards as AWS writes them).
MANAGED_POLICY_GRANTS: dict[str, tuple[str, ...]] = {
    "arn:aws:iam::aws:policy/SecurityAudit": (
        "s3:ListAllMyBuckets",
        "s3:GetBucket*",
        "s3:GetAccountPublicAccessBlock",
        "ec2:Describe*",
        "rds:Describe*",
        "route53:List*",
        "elasticbeanstalk:Describe*",
        "iam:GenerateCredentialReport",
        "iam:Get*",
        "iam:List*",
        "lambda:GetFunctionConfiguration",
        "lambda:List*",
        "cloudtrail:DescribeTrails",
        "cloudtrail:GetTrailStatus",
        "cloudtrail:GetEventSelectors",
        "guardduty:Get*",
        "guardduty:List*",
        "ecs:Describe*",
        "ecs:List*",
        "application-autoscaling:Describe*",
        "eks:DescribeCluster",
        "eks:DescribeNodeGroup",
        "eks:ListClusters",
        "eks:ListNodeGroups",
    ),
    "arn:aws:iam::aws:policy/job-function/ViewOnlyAccess": (
        "s3:ListAllMyBuckets",
        "ec2:DescribeSnapshot*",
        "ec2:DescribeSecurityGroups",
        "ec2:DescribeNetwork*",
        "ec2:DescribeAddresses",
        "rds:Describe*",
        "route53:List*",
        "elasticbeanstalk:DescribeEnvironments",
        "cloudwatch:Get*",
    ),
}

# Not in either managed policy: the template grants them explicitly.
EXPLICIT_GRANTS: tuple[str, ...] = (
    "ce:GetCostAndUsage",
    "pricing:GetProducts",
    "cloudwatch:GetMetricStatistics",
    "ce:GetSavingsPlansPurchaseRecommendation",
    "ce:GetReservationPurchaseRecommendation",
)


def granted_by_managed_policies(action: str) -> bool:
    return any(
        fnmatch.fnmatchcase(action.lower(), pattern.lower())
        for patterns in MANAGED_POLICY_GRANTS.values()
        for pattern in patterns
    )


def is_granted(action: str) -> bool:
    return action in EXPLICIT_GRANTS or granted_by_managed_policies(action)
