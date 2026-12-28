"""A scan whose worker disappeared does not run for ever."""

from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.scan import Scan
from app.services.interrupted_scans import INTERRUPTED_MESSAGE, fail_interrupted_scans
from app.workers import tasks
from app.workers.celery_app import celery_app
from tests.factories import make_tenant

START = datetime(2026, 12, 28, 9, 0)


async def test_only_scans_older_than_the_worker_are_closed(db_session: AsyncSession) -> None:
    tenant = await make_tenant(db_session, "a@example.com")

    def scan(status: str, minutes: int) -> Scan:
        row = Scan(
            cloud_account_id=tenant.account.id,
            status=status,
            started_at=START + timedelta(minutes=minutes),
        )
        db_session.add(row)
        return row

    lost, running, done = scan("in_progress", -5), scan("in_progress", 1), scan("completed", -5)
    await db_session.commit()

    assert await fail_interrupted_scans(db_session, START) == 1
    assert (lost.status, lost.error_message) == ("failed", INTERRUPTED_MESSAGE)
    assert lost.completed_at is not None
    assert (running.status, done.status) == ("in_progress", "completed")
    assert done.error_message is None


def test_the_regular_sweep_waits_longer_than_any_task_can_last() -> None:
    assert tasks.INTERRUPTED_AFTER.total_seconds() > celery_app.conf.task_time_limit
    scheduled = {entry["task"] for entry in celery_app.conf.beat_schedule.values()}
    assert tasks.close_interrupted_scans.name in scheduled


def test_a_new_worker_closes_the_scans_of_the_previous_one(monkeypatch) -> None:
    sent: list[str] = []
    monkeypatch.setattr(tasks.close_interrupted_scans, "delay", sent.append)
    tasks._remember_worker_start()
    tasks._close_scans_of_the_previous_worker()
    assert sent == [tasks._worker_started_at.isoformat()]
