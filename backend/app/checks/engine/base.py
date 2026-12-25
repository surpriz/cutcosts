"""Interface every control implements.

A control is done only when it produces: an action type and a category, a
justified default severity, a monthly cost and saving (explicit 0 for a pure
risk), a complete fix guidance, English and French titles, and a test on one
positive and one negative case.
"""

import uuid
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.domain.enums import (
    ACCOUNT_RESOURCE_TYPE,
    ActionType,
    ControlSource,
    Environment,
    FindingCategory,
    Severity,
)
from app.domain.fix_guidance import FixGuidance
from app.domain.money import Money

ENGINE_VERSION = "0.1.0"


@dataclass(frozen=True)
class ControlSpec:
    """Static description of a control."""

    id: str  # public id, e.g. "AWS-01"
    provider: str
    title_en: str
    title_fr: str
    action_type: ActionType
    finding_category: FindingCategory
    default_severity: Severity
    source: ControlSource = ControlSource.INTERNAL
    mappings: dict[str, list[str]] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckContext:
    """What a control receives to inspect one cloud account.

    ``session`` is the read-only provider session (e.g. an aioboto3 session
    from an assumed role). Controls never write to the customer's cloud.
    """

    organization_id: uuid.UUID
    cloud_account_id: uuid.UUID
    provider: str
    account_identifier: str
    account_name: str
    billing_currency: str
    regions: tuple[str, ...] = ()
    client_id: uuid.UUID | None = None
    scan_id: uuid.UUID | None = None
    is_demo: bool = False
    session: Any = None
    # Per-scan cache shared by the controls of one run (e.g. a price book),
    # so the same lookup is not repeated by every control.
    shared: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class ResourceRef:
    """The resource a finding is about, as the cloud provider names it."""

    resource_id: str
    resource_type: str
    region: str | None = None
    name: str | None = None
    tags: dict[str, Any] | None = None
    last_activity_at: datetime | None = None
    managed_by_iac: bool | None = None


def account_resource(context: CheckContext) -> ResourceRef:
    """Synthetic resource for account-level controls (root MFA, CloudTrail...)."""
    return ResourceRef(
        resource_id=context.account_identifier,
        resource_type=ACCOUNT_RESOURCE_TYPE,
        name=context.account_name,
    )


@dataclass(frozen=True)
class FindingDraft:
    """What a control reports. The engine turns it into a stored ``Finding``."""

    resource: ResourceRef
    monthly_cost: Money
    monthly_saving: Money  # Money.zero(currency) for a pure risk
    evidence: dict[str, Any]
    fix_guidance: FixGuidance
    # Leave None to use the control default / the values deduced from tags.
    severity: Severity | None = None
    environment: Environment | None = None
    owner: str | None = None


class CheckFailedError(RuntimeError):
    """A control could not inspect the account completely.

    Raised instead of returning a partial list: a control that failed must
    never be mistaken for a clean result. ``code`` is a short, log-safe reason
    (an AWS error code, "Throttling"...); it never contains a secret.

    ``partial`` holds the problems already proven when the control could not
    see everything. They are stored, but the run still counts as failed.
    """

    def __init__(
        self,
        control_id: str,
        code: str,
        detail: str = "",
        partial: Sequence["FindingDraft"] = (),
    ) -> None:
        self.partial = tuple(partial)
        self.control_id = control_id
        self.code = code
        self.detail = detail
        message = f"{control_id}: {code}"
        super().__init__(f"{message} ({detail})" if detail else message)


class Check(ABC):
    """One control. Subclasses set ``spec`` and implement ``run``."""

    spec: ControlSpec
    # True when each region can be inspected on its own: the engine then runs
    # the control region by region, several at once, and merges the drafts.
    per_region: bool = False

    @abstractmethod
    async def run(self, context: CheckContext) -> list[FindingDraft]:
        """Inspect the account and return one draft per problem found.

        Return an empty list when everything is fine. Raise on failure: a
        control that could not run must never look like a clean result.
        """
