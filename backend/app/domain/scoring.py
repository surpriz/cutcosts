"""Health score and action priority, v1 (master plan, section 9.1).

Every weight lives here. Nothing else in the code base may hard-code one.
All amounts entering these functions are already converted to euros.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.domain.enums import RISK_ACTION_TYPES, ActionType, Environment, Severity

SEVERITY_WEIGHT: dict[Severity, Decimal] = {
    Severity.CRITICAL: Decimal("10"),
    Severity.HIGH: Decimal("5"),
    Severity.MEDIUM: Decimal("2"),
    Severity.LOW: Decimal("0.5"),
}

# Euro equivalent of closing a flaw, used to rank risk against savings.
SEVERITY_EUR_EQ: dict[Severity, Decimal] = {
    Severity.CRITICAL: Decimal("1000"),
    Severity.HIGH: Decimal("300"),
    Severity.MEDIUM: Decimal("80"),
    Severity.LOW: Decimal("10"),
}

ENV_MULTIPLIER: dict[Environment, Decimal] = {
    Environment.PROD: Decimal("1.0"),
    Environment.UNKNOWN: Decimal("0.8"),
    Environment.STAGING: Decimal("0.5"),
    Environment.DEV: Decimal("0.3"),
}

MAX_RISK_PENALTY = Decimal("60")
MAX_WASTE_PENALTY = Decimal("40")

_ZERO = Decimal("0")


@dataclass(frozen=True)
class ScoredFinding:
    """The part of an open finding the score needs."""

    action_type: ActionType
    severity: Severity
    environment: Environment
    monthly_saving_eur: Decimal = _ZERO


@dataclass(frozen=True)
class HealthScoreResult:
    score: int
    risk_penalty: Decimal
    waste_penalty: Decimal
    # True when the monthly cloud bill is unknown: the waste penalty could not
    # be computed, so the score only reflects risk. Never guess the bill.
    partial: bool


def priority_score(
    monthly_saving_eur: Decimal,
    severity: Severity,
    environment: Environment,
) -> Decimal:
    """Rank of one action: euros saved plus the euro equivalent of the risk closed."""
    saving = max(monthly_saving_eur, _ZERO)
    return saving + SEVERITY_EUR_EQ[severity] * ENV_MULTIPLIER[environment]


def reweigh_priority(
    priority: Decimal,
    severity: Severity,
    old_environment: Environment,
    new_environment: Environment,
) -> Decimal:
    """Priority after an environment correction, without converting money again.

    Only the risk part depends on the environment, so the saving already
    converted to euros stays as it is.
    """
    risk_delta = SEVERITY_EUR_EQ[severity] * (
        ENV_MULTIPLIER[new_environment] - ENV_MULTIPLIER[old_environment]
    )
    return max(priority + risk_delta, _ZERO)


def risk_penalty(findings: Iterable[ScoredFinding]) -> Decimal:
    total = sum(
        (
            SEVERITY_WEIGHT[f.severity] * ENV_MULTIPLIER[f.environment]
            for f in findings
            if f.action_type in RISK_ACTION_TYPES
        ),
        _ZERO,
    )
    return min(MAX_RISK_PENALTY, total)


def waste_penalty(total_saving_eur: Decimal, monthly_bill_eur: Decimal | None) -> Decimal:
    if monthly_bill_eur is None or monthly_bill_eur <= 0:
        return _ZERO
    share = Decimal("100") * max(total_saving_eur, _ZERO) / monthly_bill_eur
    return min(MAX_WASTE_PENALTY, share)


def health_score(
    findings: Iterable[ScoredFinding],
    monthly_bill_eur: Decimal | None,
) -> HealthScoreResult:
    """Score from 0 to 100 over the open findings of one client."""
    items = list(findings)
    risk = risk_penalty(items)
    total_saving = sum((max(f.monthly_saving_eur, _ZERO) for f in items), _ZERO)
    waste = waste_penalty(total_saving, monthly_bill_eur)
    raw = Decimal("100") - risk - waste
    score = int(raw.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return HealthScoreResult(
        score=score,
        risk_penalty=risk,
        waste_penalty=waste,
        partial=monthly_bill_eur is None or monthly_bill_eur <= 0,
    )
