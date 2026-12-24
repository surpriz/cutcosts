"""From findings to actions: what to do, once per resource (V0-12).

A finding is one problem. An action is what the user does about it. Deleting a
resource also closes the flaws found on it, so those flaws join the deletion
instead of giving opposite advice ("delete this volume", "encrypt this
volume"). That is how an action comes to cut a cost AND close a flaw.

The findings stay separate in database. No weight here: the priority of an
action is the sum of the priorities computed by ``app/domain/scoring.py``.
"""

import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

from app.domain.enums import RISK_ACTION_TYPES, ActionType


@dataclass(frozen=True)
class ActionableFinding:
    """The part of an active finding needed to build the action list."""

    id: uuid.UUID
    resource_pk: uuid.UUID
    action_type: ActionType
    priority_score: Decimal


@dataclass(frozen=True)
class PriorityAction:
    lead: ActionableFinding
    # Flaws of the same resource that disappear with it.
    closes: tuple[ActionableFinding, ...] = ()

    @property
    def priority_score(self) -> Decimal:
        return self.lead.priority_score + sum((f.priority_score for f in self.closes), Decimal("0"))


def _rank(finding: ActionableFinding) -> tuple[Decimal, str]:
    return (-finding.priority_score, str(finding.id))


def build_actions(findings: Iterable[ActionableFinding]) -> list[PriorityAction]:
    """Actions, highest priority first. Every finding appears exactly once."""
    by_resource: dict[uuid.UUID, list[ActionableFinding]] = defaultdict(list)
    for finding in findings:
        by_resource[finding.resource_pk].append(finding)

    actions: list[PriorityAction] = []
    for group in by_resource.values():
        ordered = sorted(group, key=_rank)
        deletion = next((f for f in ordered if f.action_type is ActionType.DELETE), None)
        if deletion is None:
            actions.extend(PriorityAction(f) for f in ordered)
            continue
        closes = tuple(f for f in ordered if f.action_type in RISK_ACTION_TYPES)
        actions.append(PriorityAction(deletion, closes))
        actions.extend(PriorityAction(f) for f in ordered if f is not deletion and f not in closes)
    return sorted(actions, key=lambda a: (-a.priority_score, str(a.lead.id)))
