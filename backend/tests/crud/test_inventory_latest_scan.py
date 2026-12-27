"""Each scan stores a full copy of the inventory: only the last one counts."""

from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import all_cloud_resource as crud
from app.models.all_cloud_resource import AllCloudResource
from app.models.scan import Scan
from tests.factories import Tenant, make_tenant


async def _scan(db: AsyncSession, tenant: Tenant, age_days: int, *names: str) -> None:
    scan = Scan(
        cloud_account_id=tenant.account.id,
        status="completed",
        created_at=datetime(2026, 12, 25) - timedelta(days=age_days),
    )
    db.add(scan)
    await db.flush()
    db.add_all(
        AllCloudResource(
            scan_id=scan.id,
            cloud_account_id=tenant.account.id,
            resource_type="s3_bucket",
            resource_id=name,
            resource_name=name,
            region="eu-north-1",
            estimated_monthly_cost=200.0,
            is_optimizable=True,
            potential_monthly_savings=5.0,
        )
        for name in names
    )
    await db.commit()


async def test_only_the_latest_inventory_is_listed_and_summed(db_session: AsyncSession) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    other = await make_tenant(db_session, "b@example.com")
    await _scan(db_session, tenant, 2, "kept", "deleted-since")
    await _scan(db_session, tenant, 1, "kept")
    # Its inventory failed: the previous one stays on screen.
    await _scan(db_session, tenant, 0)
    await _scan(db_session, other, 0, "foreign")
    account = tenant.account.id

    lists = [
        await crud.get_resources_by_account(db_session, account),
        await crud.get_high_cost_resources(db_session, account),
        await crud.get_optimizable_resources(db_session, account),
    ]
    stats = await crud.get_inventory_stats(db_session, account)
    breakdown = await crud.get_cost_breakdown(db_session, account)

    assert [[r.resource_id for r in rows] for rows in lists] == [["kept"]] * 3
    assert (stats["total_resources"], stats["total_monthly_cost"]) == (1, 200.0)
    assert (stats["optimizable_resources"], stats["high_cost_resources"]) == (1, 1)
    assert stats["potential_monthly_savings"] == 5.0
    assert stats["by_type"] == {"s3_bucket": 1}
    assert [line["count"] for line in breakdown["by_type"] + breakdown["by_region"]] == [1, 1]


async def test_the_inventory_is_pending_until_the_worker_is_done(db_session: AsyncSession) -> None:
    tenant = await make_tenant(db_session, "a@example.com")
    account, now = tenant.account.id, datetime(2026, 12, 27, 19, 0)
    assert not await crud.is_inventory_pending(db_session, account, now)

    scan = Scan(cloud_account_id=account, status="completed", created_at=now - timedelta(minutes=5))
    db_session.add(scan)
    await db_session.commit()
    assert await crud.is_inventory_pending(db_session, account, now)
    # A worker that died must not leave the screen waiting for ever.
    assert not await crud.is_inventory_pending(db_session, account, now + timedelta(hours=2))

    scan.duration_seconds = 600
    await db_session.commit()
    assert not await crud.is_inventory_pending(db_session, account, now)
