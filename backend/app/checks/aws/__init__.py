"""Native AWS controls (V0). They register themselves in the default registry."""

from app.checks.aws.audit_logs import CloudTrailDisabledCheck, GuardDutyDisabledCheck
from app.checks.aws.commitments import MissingCommitmentCheck
from app.checks.aws.common import AwsCheck
from app.checks.aws.dangling_dns import DanglingDnsRecord
from app.checks.aws.eks_spot import NonProductionNodesOnDemandCheck
from app.checks.aws.encryption import UnencryptedStorageCheck
from app.checks.aws.fargate import OversizedFargateServiceCheck
from app.checks.aws.iam import ConsoleUserWithoutMfaCheck, RootAccountCheck, StaleAccessKeyCheck
from app.checks.aws.rds_public import PublicRdsInstance
from app.checks.aws.s3_public import PublicS3Bucket
from app.checks.aws.secrets import LambdaPlaintextSecretCheck
from app.checks.aws.security_groups import OpenDatabasePort, OpenRemoteAdmin
from app.checks.aws.snapshots_public import PublicSnapshot
from app.checks.engine.registry import CheckRegistry, registry

EXPOSURE_CHECKS: tuple[type[AwsCheck], ...] = (
    PublicS3Bucket,
    PublicSnapshot,
    OpenRemoteAdmin,
    OpenDatabasePort,
    PublicRdsInstance,
    DanglingDnsRecord,
)

# AWS-06 to AWS-12: IAM hygiene, logging, encryption, secrets.
POSTURE_CHECKS: tuple[type[AwsCheck], ...] = (
    RootAccountCheck,
    ConsoleUserWithoutMfaCheck,
    StaleAccessKeyCheck,
    CloudTrailDisabledCheck,
    GuardDutyDisabledCheck,
    UnencryptedStorageCheck,
    LambdaPlaintextSecretCheck,
)

# The other waste controls (AWS-14 to AWS-19) come from the legacy scanner.
COST_CHECKS: tuple[type[AwsCheck], ...] = (
    MissingCommitmentCheck,
    OversizedFargateServiceCheck,
    NonProductionNodesOnDemandCheck,
)

AWS_CHECKS: tuple[type[AwsCheck], ...] = EXPOSURE_CHECKS + POSTURE_CHECKS + COST_CHECKS


def register_aws_checks(target: CheckRegistry = registry) -> None:
    """Idempotent: importing this package twice registers nothing twice."""
    for check_class in AWS_CHECKS:
        if check_class.spec.id not in target:
            target.register(check_class())


register_aws_checks()

__all__ = [
    "AWS_CHECKS",
    "COST_CHECKS",
    "EXPOSURE_CHECKS",
    "POSTURE_CHECKS",
    "register_aws_checks",
]
