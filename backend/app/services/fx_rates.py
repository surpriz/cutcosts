"""Exchange rates of the European Central Bank, dated and cached in database.

The worker refreshes them (daily, and at scan time when the cache is old). The
API only reads the table: a page never waits for the ECB. When the ECB cannot
be reached, the last known rates are used with their own date. No rate is ever
made up: with an empty table, amounts in another currency do not convert.
"""

from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

import httpx
import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.findings_service import utcnow
from app.domain.money import DatedFxRates, normalize_currency
from app.models.fx_rate import FxRate

logger = structlog.get_logger(__name__)

ECB_DAILY_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
CACHE_MAX_AGE = timedelta(hours=12)
_CUBE = "{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}Cube"

Fetcher = Callable[[], Awaitable[str]]


class FxSourceError(RuntimeError):
    """The ECB file could not be read."""


def parse_ecb_rates(xml: str) -> tuple[date, dict[str, Decimal]]:
    """Publication date and value of 1 EUR in each currency."""
    try:
        day = next(node for node in ElementTree.fromstring(xml).iter(_CUBE) if node.get("time"))
        as_of = date.fromisoformat(day.attrib["time"])
        rates = {
            normalize_currency(node.attrib["currency"]): Decimal(node.attrib["rate"])
            for node in day.iter(_CUBE)
            if node.get("currency")
        }
    except (ElementTree.ParseError, StopIteration, KeyError, ValueError, InvalidOperation) as exc:
        raise FxSourceError(f"unreadable ECB file: {type(exc).__name__}") from exc
    if not rates or any(not rate.is_finite() or rate <= 0 for rate in rates.values()):
        raise FxSourceError("ECB file without usable rates")
    return as_of, rates


async def fetch_ecb_xml() -> str:
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(ECB_DAILY_URL)
            response.raise_for_status()
            return response.text
    except httpx.HTTPError as exc:
        raise FxSourceError(f"ECB unreachable: {type(exc).__name__}") from exc


async def _latest_rows(db: AsyncSession) -> list[FxRate]:
    latest = select(func.max(FxRate.rate_date)).scalar_subquery()
    result = await db.execute(select(FxRate).where(FxRate.rate_date == latest))
    return list(result.scalars().all())


def _to_rates(rows: list[FxRate]) -> DatedFxRates:
    return DatedFxRates(
        rows[0].rate_date if rows else None,
        {row.currency: row.units_per_eur for row in rows},
    )


async def stored_fx_rates(db: AsyncSession) -> DatedFxRates:
    """Last known rates, without any network call. For the API."""
    return _to_rates(await _latest_rows(db))


async def _store(db: AsyncSession, as_of: date, rates: dict[str, Decimal], now: datetime) -> None:
    result = await db.execute(select(FxRate).where(FxRate.rate_date == as_of))
    known = {row.currency: row for row in result.scalars().all()}
    try:
        async with db.begin_nested():
            for currency, value in rates.items():
                row = known.get(currency)
                if row is None:
                    db.add(
                        FxRate(
                            rate_date=as_of,
                            currency=currency,
                            units_per_eur=value,
                            fetched_at=now,
                        )
                    )
                else:
                    row.units_per_eur = value
                    row.fetched_at = now
    except IntegrityError:
        # Another worker stored the same day in the meantime: same rates.
        logger.info("fx_rates.already_stored", as_of=as_of.isoformat())


async def current_fx_rates(
    db: AsyncSession,
    *,
    fetch: Fetcher = fetch_ecb_xml,
    max_age: timedelta = CACHE_MAX_AGE,
    now: datetime | None = None,
) -> DatedFxRates:
    """Rates for the worker: cached, refreshed from the ECB when old. Flushes."""
    current = now or utcnow()
    rows = await _latest_rows(db)
    if rows and current - min(row.fetched_at for row in rows) < max_age:
        return _to_rates(rows)
    try:
        as_of, rates = parse_ecb_rates(await fetch())
    except FxSourceError as exc:
        logger.warning(
            "fx_rates.refresh_failed",
            error=str(exc),
            using=rows[0].rate_date.isoformat() if rows else None,
        )
        return _to_rates(rows)
    await _store(db, as_of, rates, current)
    return _to_rates(await _latest_rows(db))
