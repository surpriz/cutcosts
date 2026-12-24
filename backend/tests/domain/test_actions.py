"""Grouping findings into actions: cost and risk in the same line."""

import uuid
from decimal import Decimal

from app.domain.actions import ActionableFinding, build_actions
from app.domain.enums import ActionType, Environment, Severity
from app.domain.scoring import priority_score

VOLUME, OTHER_VOLUME, BUCKET = (uuid.UUID(int=n) for n in (1, 2, 3))


def finding(
    resource: uuid.UUID, action: ActionType, saving: str = "0", severity: Severity = Severity.LOW
) -> ActionableFinding:
    score = priority_score(Decimal(saving), severity, Environment.PROD)
    return ActionableFinding(uuid.uuid4(), resource, action, score)


def test_cutting_a_cost_and_closing_a_flaw_ranks_before_each_alone() -> None:
    delete = finding(VOLUME, ActionType.DELETE, "200")
    flaw = finding(VOLUME, ActionType.SECURE, severity=Severity.HIGH)
    saving_only = finding(OTHER_VOLUME, ActionType.DELETE, "200")
    risk_only = finding(BUCKET, ActionType.SECURE, severity=Severity.HIGH)

    first, *rest = build_actions([risk_only, saving_only, flaw, delete])

    assert first.lead is delete and first.closes == (flaw,)
    assert {action.lead.id for action in rest} == {saving_only.id, risk_only.id}
    assert all(first.priority_score > action.priority_score for action in rest)


def test_flaws_stay_separate_when_nothing_is_deleted() -> None:
    resize = finding(VOLUME, ActionType.OPTIMIZE, "50")
    flaw = finding(VOLUME, ActionType.SECURE, severity=Severity.HIGH)
    actions = build_actions([resize, flaw])
    assert [(a.lead, a.closes) for a in actions] == [(flaw, ()), (resize, ())]


def test_every_finding_appears_exactly_once() -> None:
    findings = [
        finding(VOLUME, ActionType.DELETE, "5"),
        finding(VOLUME, ActionType.DELETE, "9"),
        finding(VOLUME, ActionType.OPTIMIZE, "3"),
        finding(VOLUME, ActionType.SECURE),
        finding(VOLUME, ActionType.DEFEND),
        finding(BUCKET, ActionType.SECURE),
    ]
    listed = [f.id for a in build_actions(findings) for f in (a.lead, *a.closes)]
    assert sorted(listed, key=str) == sorted((f.id for f in findings), key=str)
