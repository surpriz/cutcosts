"""Enumerations shared by the unified Asset x Cost x Risk model.

Stored as plain strings in the database (same convention as ``ScanStatus``),
so adding a value never needs a database enum migration.
"""

from enum import Enum


class ActionType(str, Enum):
    """The four verbs of the product promise."""

    DELETE = "delete"
    OPTIMIZE = "optimize"
    SECURE = "secure"
    DEFEND = "defend"


RISK_ACTION_TYPES = frozenset({ActionType.SECURE, ActionType.DEFEND})


class FindingCategory(str, Enum):
    IDLE_RESOURCE = "idle_resource"
    RIGHTSIZING = "rightsizing"
    COMMITMENT = "commitment"
    PUBLIC_EXPOSURE = "public_exposure"
    IAM_HYGIENE = "iam_hygiene"
    SECRET_LEAK = "secret_leak"
    ENCRYPTION = "encryption"
    LOGGING = "logging"
    IAC_DRIFT = "iac_drift"
    POSSIBLE_ABUSE = "possible_abuse"


class Severity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Environment(str, Enum):
    PROD = "prod"
    STAGING = "staging"
    DEV = "dev"
    UNKNOWN = "unknown"


class FindingStatus(str, Enum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    SNOOZED = "snoozed"
    RESOLVED = "resolved"
    IGNORED = "ignored"


# Statuses that still count in the health score and the action list.
ACTIVE_FINDING_STATUSES = frozenset(
    {FindingStatus.OPEN, FindingStatus.ACKNOWLEDGED, FindingStatus.SNOOZED}
)


class DowntimeRisk(str, Enum):
    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ControlSource(str, Enum):
    INTERNAL = "internal"
    PROWLER = "prowler"
    TRIVY = "trivy"


class OrganizationType(str, Enum):
    DIRECT = "direct"
    MSP = "msp"


class MemberRole(str, Enum):
    OWNER = "owner"
    ADMIN = "admin"
    VIEWER = "viewer"


class ConnectionMethod(str, Enum):
    """How CutCosts reaches a customer cloud account."""

    LEGACY_KEYS = "legacy_keys"  # stored long-lived keys, being phased out (rule 7.2)
    ROLE = "role"  # sts:AssumeRole + ExternalId, nothing secret stored
    APP_CONSENT = "app_consent"  # Azure: CutCosts application + custom role, same rule


class ConnectionStatus(str, Enum):
    """Whether CutCosts can currently reach a cloud account."""

    PENDING = "pending"  # ExternalId issued, role not verified yet
    CONNECTED = "connected"
    ERROR = "error"  # last verification or scan could not assume the role


class TokenService(str, Enum):
    """Third-party services whose token the vault can hold (rule 7.3)."""

    SLACK = "slack"
    TEAMS = "teams"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    GITHUB = "github"


# Connected channel by channel (V1-04), not with a single token.
CHAT_SERVICES = frozenset({TokenService.SLACK, TokenService.TEAMS})


class ReportStatus(str, Enum):
    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"


class RemediationType(str, Enum):
    MANUAL = "manual"
    ONE_CLICK = "one_click"
    PULL_REQUEST = "pull_request"


# Synthetic resource type used by account-level controls (root MFA, CloudTrail...).
ACCOUNT_RESOURCE_TYPE = "account"
UNASSIGNED_OWNER = "unassigned"
