"""Money, environment deduction and fix guidance structure."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from app.domain.enums import Environment
from app.domain.environment import infer_environment, infer_owner
from app.domain.fix_guidance import FixGuidance
from app.domain.money import (
    CurrencyMismatchError,
    Money,
    StaticFxRates,
    UnknownCurrencyError,
    convert,
)

FX = StaticFxRates("EUR", {"USD": Decimal("1.25"), "GBP": Decimal("0.80")})


class TestMoney:
    def test_normalizes_currency_and_float_input(self) -> None:
        money = Money(0.1, "usd")  # type: ignore[arg-type]
        assert money == Money(Decimal("0.1"), "USD")

    @pytest.mark.parametrize("code", ["", "EU", "EURO", "12E"])
    def test_rejects_invalid_currency(self, code: str) -> None:
        with pytest.raises(ValueError):
            Money(Decimal("1"), code)

    def test_adding_two_currencies_is_refused(self) -> None:
        with pytest.raises(CurrencyMismatchError):
            Money(Decimal("1"), "EUR") + Money(Decimal("1"), "USD")

    def test_convert_usd_to_eur(self) -> None:
        assert convert(Money(Decimal("125"), "USD"), "EUR", FX) == Money(Decimal("100"), "EUR")

    def test_convert_between_two_non_base_currencies(self) -> None:
        converted = convert(Money(Decimal("125"), "USD"), "GBP", FX)
        assert converted == Money(Decimal("80"), "GBP")

    def test_same_currency_is_untouched(self) -> None:
        money = Money(Decimal("12.3456"), "EUR")
        assert convert(money, "eur", FX) is money

    def test_unknown_currency_raises_instead_of_guessing(self) -> None:
        with pytest.raises(UnknownCurrencyError):
            convert(Money(Decimal("1"), "JPY"), "EUR", FX)

    def test_rounded_half_up(self) -> None:
        assert Money(Decimal("1.005"), "EUR").rounded().amount == Decimal("1.01")


class TestEnvironment:
    @pytest.mark.parametrize(
        ("tags", "expected"),
        [
            ({"Environment": "Production"}, Environment.PROD),
            ({"env": "stg"}, Environment.STAGING),
            ({"Stage": "dev"}, Environment.DEV),
            ({"env": "eu-prod-01"}, Environment.PROD),
            ({"team": "payments"}, Environment.UNKNOWN),
            (None, Environment.UNKNOWN),
        ],
    )
    def test_from_tags(self, tags: dict[str, str] | None, expected: Environment) -> None:
        assert infer_environment(tags) is expected

    def test_tags_win_over_account_name(self) -> None:
        assert infer_environment({"env": "dev"}, account_name="acme-prod") is Environment.DEV

    def test_falls_back_to_account_then_resource_name(self) -> None:
        assert infer_environment({}, account_name="acme-prod") is Environment.PROD
        assert infer_environment({}, "acme", "api-staging-db") is Environment.STAGING

    def test_does_not_match_inside_a_word(self) -> None:
        # "product" and "devices" are not environments.
        assert infer_environment({}, "product-catalog", "devices") is Environment.UNKNOWN

    def test_owner_from_tags_or_unassigned(self) -> None:
        assert infer_owner({"Owner": "alice@example.com"}) == "alice@example.com"
        assert infer_owner({"Team": "platform"}) == "platform"
        assert infer_owner({"env": "prod"}) == "unassigned"
        assert infer_owner(None) == "unassigned"


def _guidance(**overrides: object) -> dict[str, object]:
    data: dict[str, object] = {
        "summary_en": "Delete the unattached EBS volume vol-0abc (eu-west-3).",
        "summary_fr": "Supprimer le volume EBS non attaché vol-0abc (eu-west-3).",
        "why_en": "It costs money and nobody uses it.",
        "why_fr": "Il coûte de l'argent et personne ne s'en sert.",
        "cli": "aws ec2 delete-volume --volume-id vol-0abc --region eu-west-3",
        "downtime_risk": "none",
        "reversible": False,
        "prerequisites": ["Create a snapshot first if the data may be needed"],
    }
    data.update(overrides)
    return data


class TestFixGuidance:
    def test_valid(self) -> None:
        guidance = FixGuidance.model_validate(_guidance())
        assert guidance.iac.terraform is None
        assert guidance.model_dump(mode="json")["downtime_risk"] == "none"

    @pytest.mark.parametrize(
        "missing",
        ["summary_en", "summary_fr", "why_en", "why_fr", "cli", "downtime_risk", "reversible"],
    )
    def test_minimal_fields_are_mandatory(self, missing: str) -> None:
        data = _guidance()
        del data[missing]
        with pytest.raises(ValidationError):
            FixGuidance.model_validate(data)

    def test_blank_command_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            FixGuidance.model_validate(_guidance(cli="   "))

    def test_irreversible_fix_needs_a_prerequisite(self) -> None:
        with pytest.raises(ValidationError):
            FixGuidance.model_validate(_guidance(prerequisites=[]))

    def test_reversible_fix_needs_none(self) -> None:
        FixGuidance.model_validate(_guidance(reversible=True, prerequisites=[]))

    def test_unknown_field_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            FixGuidance.model_validate(_guidance(auto_apply=True))
