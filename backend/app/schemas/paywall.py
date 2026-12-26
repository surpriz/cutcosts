"""What the organization's plan lets its members see."""

from dataclasses import dataclass


@dataclass(frozen=True)
class PaywallContext:
    """Free / paid state of the current organization.

    Attributes:
        can_view_details: the plan carries ``has_finding_details``.
    """

    can_view_details: bool
