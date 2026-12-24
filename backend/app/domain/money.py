"""Money with its currency. Amounts are never bare numbers (master plan 8.4).

Amounts are stored in the billing currency of the cloud account and converted
only for display and for scoring, through an ``FxRates`` source.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

DEFAULT_DISPLAY_CURRENCY = "EUR"
_CENTS = Decimal("0.01")


class CurrencyMismatchError(ValueError):
    """Raised when two amounts in different currencies are combined."""


class UnknownCurrencyError(LookupError):
    """Raised when no exchange rate is known for a currency."""


def normalize_currency(code: str) -> str:
    """Return an upper-case ISO 4217 code, or raise ``ValueError``."""
    cleaned = code.strip().upper()
    if len(cleaned) != 3 or not cleaned.isalpha():
        raise ValueError(f"Invalid ISO 4217 currency code: {code!r}")
    return cleaned


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Decimal):
            # Go through str() so a float like 0.1 does not carry binary noise.
            object.__setattr__(self, "amount", Decimal(str(self.amount)))
        object.__setattr__(self, "currency", normalize_currency(self.currency))

    @classmethod
    def zero(cls, currency: str) -> "Money":
        return cls(Decimal("0"), currency)

    def __add__(self, other: "Money") -> "Money":
        if other.currency != self.currency:
            raise CurrencyMismatchError(
                f"Cannot add {other.currency} to {self.currency}: convert first"
            )
        return Money(self.amount + other.amount, self.currency)

    def rounded(self) -> "Money":
        return Money(self.amount.quantize(_CENTS, rounding=ROUND_HALF_UP), self.currency)


class FxRates(Protocol):
    """Source of exchange rates. Production uses ``DatedFxRates``."""

    def rate(self, from_currency: str, to_currency: str) -> Decimal:
        """How many units of ``to_currency`` one unit of ``from_currency`` buys."""
        ...


class StaticFxRates:
    """Fixed table of rates against one base currency.

    ``rates`` gives the value of one unit of the base in each currency, e.g.
    ``StaticFxRates("EUR", {"USD": Decimal("1.10")})`` means 1 EUR = 1.10 USD.
    """

    def __init__(self, base: str, rates: dict[str, Decimal]) -> None:
        self._base = normalize_currency(base)
        self._rates = {
            normalize_currency(code): Decimal(str(value)) for code, value in rates.items()
        }
        self._rates[self._base] = Decimal("1")
        for code, value in self._rates.items():
            if value <= 0:
                raise ValueError(f"Exchange rate for {code} must be positive")

    def rate(self, from_currency: str, to_currency: str) -> Decimal:
        source = normalize_currency(from_currency)
        target = normalize_currency(to_currency)
        if source == target:
            return Decimal("1")
        try:
            return self._rates[target] / self._rates[source]
        except KeyError as exc:
            raise UnknownCurrencyError(f"No exchange rate for {exc.args[0]}") from exc


class DatedFxRates(StaticFxRates):
    """Reference rates published on one day. ``as_of`` is shown to the user.

    Without any known rate, ``as_of`` is None: only same-currency and zero
    amounts convert, anything else raises instead of using a made-up rate.
    """

    def __init__(self, as_of: date | None, rates: dict[str, Decimal]) -> None:
        super().__init__(DEFAULT_DISPLAY_CURRENCY, rates)
        self.as_of = as_of


def convert(money: Money, to_currency: str, fx: FxRates) -> Money:
    target = normalize_currency(to_currency)
    if money.currency == target:
        return money
    if money.amount == 0:
        # Zero is zero in every currency: no rate needed, none invented.
        return Money.zero(target)
    return Money(money.amount * fx.rate(money.currency, target), target)
