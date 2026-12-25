"""Sum of the savings CutCosts identified. The only place that adds up the ledger.

The public counter and the refund guarantee must read their figures here, so
demo data can never inflate them.
"""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.money import Money
from app.models.finding import SavingsLedger


async def identified_savings(
    db: AsyncSession,
    *,
    organization_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> list[Money]:
    """Monthly savings identified in [since, until), one amount per currency.

    Without ``organization_id`` it covers every customer, for the public
    counter. Demo data is always left out: a demo organization gets nothing.
    """
    statement = select(SavingsLedger.currency, func.sum(SavingsLedger.amount)).where(
        SavingsLedger.is_demo.is_(False)
    )
    if organization_id is not None:
        statement = statement.where(SavingsLedger.organization_id == organization_id)
    if since is not None:
        statement = statement.where(SavingsLedger.identified_at >= since)
    if until is not None:
        statement = statement.where(SavingsLedger.identified_at < until)
    rows = await db.execute(
        statement.group_by(SavingsLedger.currency).order_by(SavingsLedger.currency)
    )
    return [Money(amount, currency) for currency, amount in rows.all()]
