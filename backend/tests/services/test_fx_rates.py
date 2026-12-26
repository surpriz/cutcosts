"""Dated ECB rates: parsing, cache, ECB down (V0-12)."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.money import Money, UnknownCurrencyError, convert
from app.services.fx_rates import (
    FxSourceError,
    current_fx_rates,
    parse_ecb_rates,
    stored_fx_rates,
)

NOW = datetime(2027, 1, 11, 9, 0)


def ecb(day: str, usd: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01"
 xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"><Cube><Cube time='{day}'>
<Cube currency='USD' rate='{usd}'/><Cube currency='GBP' rate='0.80'/>
</Cube></Cube></gesmes:Envelope>"""


class Source:
    def __init__(self, *answers: str | Exception) -> None:
        self.answers = list(answers)
        self.calls = 0

    async def __call__(self) -> str:
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_parses_day_and_rates() -> None:
    assert parse_ecb_rates(ecb("2027-01-08", "1.25")) == (
        date(2027, 1, 8),
        {"USD": Decimal("1.25"), "GBP": Decimal("0.80")},
    )


@pytest.mark.parametrize("bad", ["", "<html/>", ecb("2027-01-08", "0"), ecb("nope", "1.2")])
def test_unusable_file_is_refused(bad: str) -> None:
    with pytest.raises(FxSourceError):
        parse_ecb_rates(bad)


async def test_fetched_once_then_cached(db_session: AsyncSession) -> None:
    source = Source(ecb("2027-01-08", "1.25"))

    first = await current_fx_rates(db_session, fetch=source, now=NOW)
    again = await current_fx_rates(db_session, fetch=source, now=NOW + timedelta(hours=1))

    assert source.calls == 1
    assert first.as_of == again.as_of == date(2027, 1, 8)
    assert convert(Money(Decimal("25"), "USD"), "EUR", again).amount == Decimal("20")
    assert (await stored_fx_rates(db_session)).as_of == date(2027, 1, 8)


async def test_same_day_confirmed_then_new_day(db_session: AsyncSession) -> None:
    source = Source(ecb("2027-01-08", "1.25"), ecb("2027-01-08", "1.25"), ecb("2027-01-11", "1.10"))
    for hours in (0, 13):
        fx = await current_fx_rates(db_session, fetch=source, now=NOW + timedelta(hours=hours))
        assert fx.as_of == date(2027, 1, 8)

    fx = await current_fx_rates(db_session, fetch=source, now=NOW + timedelta(hours=26))
    assert fx.as_of == date(2027, 1, 11)
    assert fx.rate("EUR", "USD") == Decimal("1.10")


async def test_ecb_down_keeps_last_rates_with_their_date(db_session: AsyncSession) -> None:
    source = Source(ecb("2027-01-08", "1.25"), FxSourceError("down"))
    await current_fx_rates(db_session, fetch=source, now=NOW)

    fx = await current_fx_rates(db_session, fetch=source, now=NOW + timedelta(days=3))

    assert source.calls == 2
    assert fx.as_of == date(2027, 1, 8)


async def test_no_rate_ever_known_invents_nothing(db_session: AsyncSession) -> None:
    fx = await current_fx_rates(db_session, fetch=Source(FxSourceError("down")), now=NOW)

    assert fx.as_of is None
    assert convert(Money.zero("USD"), "EUR", fx) == Money.zero("EUR")
    with pytest.raises(UnknownCurrencyError):
        convert(Money(Decimal("1"), "USD"), "EUR", fx)
