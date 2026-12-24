"""Health score and priority: the heart of the cost x risk differentiator."""

from decimal import Decimal

import pytest

from app.domain.enums import ActionType, Environment, Severity
from app.domain.scoring import (
    ENV_MULTIPLIER,
    MAX_RISK_PENALTY,
    MAX_WASTE_PENALTY,
    SEVERITY_EUR_EQ,
    ScoredFinding,
    health_score,
    priority_score,
    risk_penalty,
    waste_penalty,
)


def _risk(severity: Severity, environment: Environment = Environment.PROD) -> ScoredFinding:
    return ScoredFinding(ActionType.SECURE, severity, environment)


def _waste(saving: str, environment: Environment = Environment.PROD) -> ScoredFinding:
    return ScoredFinding(ActionType.DELETE, Severity.LOW, environment, Decimal(saving))


class TestPriorityScore:
    def test_action_that_saves_money_and_closes_a_flaw_ranks_first(self) -> None:
        """An action cutting a cost AND closing a flaw outranks either alone."""
        both = priority_score(Decimal("200"), Severity.HIGH, Environment.PROD)
        saving_only = priority_score(Decimal("200"), Severity.LOW, Environment.PROD)
        risk_only = priority_score(Decimal("0"), Severity.HIGH, Environment.PROD)

        assert both == Decimal("500")
        assert both > saving_only
        assert both > risk_only

    def test_pure_risk_is_worth_its_euro_equivalent(self) -> None:
        assert priority_score(Decimal("0"), Severity.CRITICAL, Environment.PROD) == Decimal("1000")

    def test_environment_lowers_the_risk_part_only(self) -> None:
        prod = priority_score(Decimal("100"), Severity.HIGH, Environment.PROD)
        dev = priority_score(Decimal("100"), Severity.HIGH, Environment.DEV)

        assert prod == Decimal("400")
        assert dev == Decimal("100") + Decimal("300") * Decimal("0.3")

    def test_negative_saving_never_lowers_priority(self) -> None:
        assert priority_score(Decimal("-50"), Severity.LOW, Environment.PROD) == Decimal("10")

    def test_big_saving_can_outrank_a_critical_flaw(self) -> None:
        # Documented consequence of ranking in euros: to revisit with pilots.
        waste = priority_score(Decimal("1500"), Severity.LOW, Environment.PROD)
        flaw = priority_score(Decimal("0"), Severity.CRITICAL, Environment.PROD)
        assert waste > flaw


class TestRiskPenalty:
    def test_sums_weights_with_environment_multiplier(self) -> None:
        findings = [
            _risk(Severity.CRITICAL, Environment.PROD),  # 10
            _risk(Severity.HIGH, Environment.STAGING),  # 2.5
            _risk(Severity.MEDIUM, Environment.DEV),  # 0.6
        ]
        assert risk_penalty(findings) == Decimal("13.1")

    def test_waste_findings_do_not_count_as_risk(self) -> None:
        assert risk_penalty([_waste("500")]) == Decimal("0")

    def test_defend_findings_count_as_risk(self) -> None:
        finding = ScoredFinding(ActionType.DEFEND, Severity.HIGH, Environment.PROD)
        assert risk_penalty([finding]) == Decimal("5")

    def test_capped(self) -> None:
        assert risk_penalty([_risk(Severity.CRITICAL)] * 20) == MAX_RISK_PENALTY


class TestWastePenalty:
    def test_share_of_the_bill(self) -> None:
        assert waste_penalty(Decimal("1000"), Decimal("10000")) == Decimal("10")

    def test_capped(self) -> None:
        assert waste_penalty(Decimal("9000"), Decimal("10000")) == MAX_WASTE_PENALTY

    @pytest.mark.parametrize("bill", [None, Decimal("0"), Decimal("-5")])
    def test_unknown_bill_gives_no_penalty(self, bill: Decimal | None) -> None:
        assert waste_penalty(Decimal("1000"), bill) == Decimal("0")


class TestHealthScore:
    def test_clean_account(self) -> None:
        result = health_score([], Decimal("5000"))
        assert (result.score, result.partial) == (100, False)

    def test_combines_risk_and_waste(self) -> None:
        findings = [_risk(Severity.CRITICAL), _risk(Severity.HIGH), _waste("1000")]
        result = health_score(findings, Decimal("10000"))

        assert result.risk_penalty == Decimal("15")
        assert result.waste_penalty == Decimal("10")
        assert result.score == 75

    def test_never_below_zero(self) -> None:
        findings = [_risk(Severity.CRITICAL)] * 20 + [_waste("9000")]
        assert health_score(findings, Decimal("10000")).score == 0

    def test_unknown_bill_is_flagged_partial_not_guessed(self) -> None:
        result = health_score([_waste("1000")], None)
        assert result.waste_penalty == Decimal("0")
        assert result.partial is True
        assert result.score == 100

    def test_rounds_half_up(self) -> None:
        # 100 - 0.5 = 99.5 -> 100
        assert health_score([_risk(Severity.LOW)], Decimal("1000")).score == 100
        # 100 - 2.5 = 97.5 -> 98
        assert (
            health_score([_risk(Severity.HIGH, Environment.STAGING)], Decimal("1000")).score == 98
        )


def test_every_enum_value_has_a_weight() -> None:
    assert set(SEVERITY_EUR_EQ) == set(Severity)
    assert set(ENV_MULTIPLIER) == set(Environment)


class TestReweighPriority:
    def test_matches_a_fresh_computation(self) -> None:
        from app.domain.scoring import reweigh_priority

        for severity in Severity:
            for old in Environment:
                for new in Environment:
                    before = priority_score(Decimal("42"), severity, old)
                    assert reweigh_priority(before, severity, old, new) == priority_score(
                        Decimal("42"), severity, new
                    )


class TestCleanOwner:
    def test_trims_and_refuses_empty_or_too_long(self) -> None:
        from app.domain.findings_service import FindingRuleError, clean_owner

        assert clean_owner("  data \n team ") == "data team"
        for bad in ("", "   ", "x" * 256):
            with pytest.raises(FindingRuleError):
                clean_owner(bad)
