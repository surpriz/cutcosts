"""ML data is collected only for users who opted in, and old data is purged."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import cloud_account as cloud_account_crud
from app.crud import scan as scan_crud
from app.models.cost_trend_data import CostTrendData
from app.models.ml_training_data import MLTrainingData
from app.models.orphan_resource import OrphanResource
from app.models.scan import ScanType
from app.models.user import User
from app.models.user_action_pattern import UserActionPattern
from app.models.user_preferences import UserPreferences
from app.schemas.cloud_account import CloudAccountCreate
from app.schemas.scan import ScanCreate
from app.services.ml_data_collector import (
    aggregate_monthly_cost_trends,
    collect_ml_training_data,
    has_ml_consent,
)
from app.services.user_action_tracker import track_user_action


async def _scan_with_resource(db: AsyncSession, user: User):
    account = await cloud_account_crud.create_cloud_account(
        db,
        user.id,
        CloudAccountCreate(
            provider="aws",
            account_name="ml-consent",
            account_identifier="123456789012",
            aws_access_key_id="AKIAIOSFODNN7EXAMPLE",
            aws_secret_access_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        ),
    )
    scan = await scan_crud.create_scan(
        db, ScanCreate(cloud_account_id=account.id, scan_type=ScanType.MANUAL)
    )
    resource = OrphanResource(
        scan_id=scan.id,
        cloud_account_id=account.id,
        resource_type="ebs_volume",
        resource_id="vol-0abc",
        region="eu-west-3",
        estimated_monthly_cost=12.5,
        resource_metadata={"created_date": "2026-01-01T00:00:00+00:00"},
        status="active",
    )
    db.add(resource)
    await db.commit()
    await db.refresh(resource)
    return account, scan, resource


async def _count(db: AsyncSession, model) -> int:
    return (await db.execute(select(func.count()).select_from(model))).scalar_one()


async def _set_consent(db: AsyncSession, user: User, consent: bool) -> None:
    db.add(UserPreferences(user_id=user.id, ml_data_collection_consent=consent))
    await db.commit()


@pytest.mark.asyncio
async def test_no_preferences_means_no_consent(db_session: AsyncSession, test_user: User):
    assert await has_ml_consent(db_session, test_user.id) is False


@pytest.mark.asyncio
async def test_nothing_collected_without_consent(db_session: AsyncSession, test_user: User):
    account, scan, resource = await _scan_with_resource(db_session, test_user)

    created = await collect_ml_training_data(scan, [resource], test_user, db_session)
    await aggregate_monthly_cost_trends(account, "2026-12", scan, [resource], db_session)
    await track_user_action(resource, "ignored", test_user, account, db_session)
    await db_session.commit()

    assert created == 0
    assert await _count(db_session, MLTrainingData) == 0
    assert await _count(db_session, CostTrendData) == 0
    assert await _count(db_session, UserActionPattern) == 0


@pytest.mark.asyncio
async def test_refused_consent_collects_nothing(db_session: AsyncSession, test_user: User):
    await _set_consent(db_session, test_user, False)
    _, scan, resource = await _scan_with_resource(db_session, test_user)

    assert await collect_ml_training_data(scan, [resource], test_user, db_session) == 0
    assert await _count(db_session, MLTrainingData) == 0


@pytest.mark.asyncio
async def test_collected_with_consent(db_session: AsyncSession, test_user: User):
    await _set_consent(db_session, test_user, True)
    _, scan, resource = await _scan_with_resource(db_session, test_user)

    created = await collect_ml_training_data(scan, [resource], test_user, db_session)
    await db_session.commit()

    assert created == 1
    assert await _count(db_session, MLTrainingData) == 1


def test_ml_purge_is_scheduled():
    from app.workers.celery_app import celery_app

    assert "app.workers.ml_tasks" in celery_app.conf.include
    tasks = {entry["task"] for entry in celery_app.conf.beat_schedule.values()}
    assert "app.workers.ml_tasks.cleanup_old_ml_data" in tasks
